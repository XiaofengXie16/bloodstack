import Foundation
import Virtualization

// Host side of the shared builder: owns one VM and relays BuildKit clients on this Mac to it.
// The process ends with the VM. The launcher starts another one when a build finds none.
func die(_ message: String) -> Never {
    print("builder: \(message)")
    exit(1)
}

let args = CommandLine.arguments
// The launcher also passes an open descriptor of the store lock, which this process holds until it ends.
guard args.count == 6 else { die("Usage: builder KERNEL RAMDISK SCRATCH FOLDER LINK") }
let env = ProcessInfo.processInfo.environment
let socketName = "builder.sock" // Relative, because a cache folder can exceed the socket path limit.
let serviceName = "buildkit.sock"
let layerName = "layers.sock"
setvbuf(stdout, nil, _IOLBF, 0)
signal(SIGPIPE, SIG_IGN)
guard FileManager.default.changeCurrentDirectoryPath(args[4]) else { die("Cannot open \(args[4])") }

struct Request: Decodable { let config: String }

/// A running build: the launcher's connection, and the BuildKit client process it named.
final class Build {
    let launcher: Int32
    var client: pid_t = 0
    init(_ launcher: Int32) { self.launcher = launcher }
}

final class Builder: NSObject, VZVirtualMachineDelegate {
    let idleAfter = Double(env["BS_BUILDER_IDLE_SECONDS"] ?? "") ?? 120
    let started = DispatchTime.now()
    var machine: VZVirtualMachine!
    var control: VZVirtioSocketConnection?
    var active = 0
    var services: [Int32: pid_t] = [:] // Open BuildKit connections and the processes that own them.
    var checks: [Int: () -> Void] = [:] // Builds waiting for the state of the store.
    var checked = 0
    var stopping = false
    var unanswered = 0
    var idleTimer: DispatchWorkItem?
    var identity = stat()

    func guestDidStop(_ virtualMachine: VZVirtualMachine) { finish(stopping ? 0 : 1) }
    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        print("builder: \(error)")
        finish(1)
    }

    /// Only remove our own socket. Someone may have deleted the folder and started another builder.
    func ownsSocket() -> Bool {
        var now = stat()
        return stat(socketName, &now) == 0 && now.st_ino == identity.st_ino && now.st_dev == identity.st_dev
    }

    func removeSockets() {
        if ownsSocket() { unlink(socketName); unlink(serviceName); unlink(layerName); unlink(args[5]) }
    }

    func finish(_ status: Int32) -> Never {
        removeSockets()
        exit(status)
    }

    func send(_ line: String) {
        guard let control else { return }
        _ = (line + "\n").withCString { write(control.fileDescriptor, $0, strlen($0)) }
    }
    func now() -> Int64 { Int64(Date().timeIntervalSince1970 * 1e9) }

    /// Later builds must not join a VM that is going away, so remove the socket first.
    func stop() {
        if stopping { return }
        stopping = true
        idleTimer?.cancel()
        removeSockets()
        send("SHUTDOWN")
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) {
            print("builder: guest did not stop in time")
            self.finish(1)
        }
    }

    func considerIdle() {
        idleTimer?.cancel()
        guard active == 0, !stopping else { return }
        let work = DispatchWorkItem { if self.active == 0 { self.stop() } }
        idleTimer = work
        DispatchQueue.main.asyncAfter(deadline: .now() + idleAfter, execute: work)
    }

    func connect(_ port: UInt32, _ done: @escaping (VZVirtioSocketConnection) -> Void) {
        guard let device = machine.socketDevices.first as? VZVirtioSocketDevice else { die("Missing socket device") }
        device.connect(toPort: port) { result in
            if case .success(let connection) = result { return done(connection) }
            if self.started.distance(to: .now()).seconds > 60 && self.control == nil {
                print("builder: guest did not start in time")
                self.finish(1)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.01) { self.connect(port, done) }
        }
    }

    /// The guest answers every line. A guest that stays silent is dead, and builds must not wait for it.
    func watch() {
        connect(2376) { connection in
            self.control = connection
            for number in self.checks.keys { self.send("CHECK \(number)") } // Builds that ended during boot.
            if self.stopping { self.send("SHUTDOWN") }
            thread {
                while let line = readLine(from: connection.fileDescriptor) {
                    DispatchQueue.main.async { self.heard(line) }
                }
            }
        }
    }

    func tick() {
        if !stopping && !ownsSocket() && active == 0 { return stop() } // The cache folder was deleted.
        guard control != nil else { return }
        if unanswered >= 12 {
            print("builder: guest stopped responding")
            finish(1)
        }
        unanswered += 1
        send("TIME \(now())")
    }

    func heard(_ line: String) {
        unanswered = 0
        let words = line.split(separator: " ")
        if words.first == "GOOD", words.count == 2, let number = Int(words[1]) { checks.removeValue(forKey: number)?() }
        if words.first == "BROKEN" {
            print("builder: the cache disk failed: \(line). Check free space on this Mac.")
            stop() // The exit closes every waiting connection.
        }
    }

    /// A launcher sends its settings, then the process id of its BuildKit client, then how the build ended.
    func accept(_ launcher: Int32) {
        guard let line = readLine(from: launcher),
              let request = try? JSONDecoder().decode(Request.self, from: Data(line.utf8)) else { close(launcher); return }
        let build = Build(launcher)
        let admitted = DispatchQueue.main.sync { () -> Bool in
            let same = request.config == env["BS_BUILDER_CONFIG"]
            // Settings belong to the VM. Restart it for new ones unless other builds are using it.
            if !same && active == 0 { stop() }
            if stopping { return false }
            active += 1
            idleTimer?.cancel()
            _ = (same ? "OK\n" : "OK different\n").withCString { write(launcher, $0, strlen($0)) }
            return true
        }
        guard admitted else { close(launcher); return }
        if let line = readLine(from: launcher), let client = pid_t(line) { build.client = client }
        _ = readLine(from: launcher)
        DispatchQueue.main.async {
            // A launcher that was killed leaves its client behind. Hanging up cancels that build.
            for (fd, owner) in self.services where owner == build.client { shutdown(fd, SHUT_RDWR) }
            self.checked += 1
            self.checks[self.checked] = {
                _ = "DONE\n".withCString { write(launcher, $0, strlen($0)) }
                close(launcher)
                self.active -= 1
                self.considerIdle()
            }
            self.send("CHECK \(self.checked)")
        }
    }

    // The connection object owns its descriptor, so keep it until both directions finish.
    func serve(_ client: Int32) {
        var owner: pid_t = 0
        var size = socklen_t(MemoryLayout<pid_t>.size)
        getsockopt(client, SOL_LOCAL, LOCAL_PEERPID, &owner, &size)
        services[client] = owner
        connect(2378) { connection in
            thread {
                let group = DispatchGroup()
                group.enter()
                thread { toClient(connection.fileDescriptor, client); group.leave() }
                toGuest(client, connection.fileDescriptor)
                group.wait()
                DispatchQueue.main.async {
                    self.services[client] = nil
                    close(client)
                    connection.close()
                }
            }
        }
    }

    /// Pass one request for a finished layer to the guest and the answer back: its size, then its content.
    /// A launcher that gets less uses BuildKit's own export.
    func layer(_ client: Int32) {
        guard control != nil, let device = machine.socketDevices.first as? VZVirtioSocketDevice else { close(client); return }
        device.connect(toPort: 2379) { result in
            guard case .success(let connection) = result else { close(client); return }
            thread {
                let guest = connection.fileDescriptor
                let buffer = UnsafeMutableRawPointer.allocate(byteCount: 1 << 20, alignment: 16)
                func pass(_ from: Int32, _ to: Int32, _ count: Int) -> Bool {
                    var left = count
                    while left > 0 {
                        let n = readSome(from, buffer, min(left, 1 << 20))
                        if n == 0 || !writeAll(to, buffer, n) { return false }
                        left -= n
                    }
                    return true
                }
                if pass(client, guest, 65) {
                    var have = 0
                    while have < 8, case let n = readSome(guest, buffer + have, 8 - have), n > 0 { have += n }
                    let size = have == 8 ? Int64(bigEndian: buffer.load(as: Int64.self)) : 0
                    if writeAll(client, buffer, have) { _ = pass(guest, client, max(0, Int(size))) }
                }
                buffer.deallocate()
                close(client)
                DispatchQueue.main.async { connection.close() }
            }
        }
    }

    func configure() throws -> VZVirtualMachineConfiguration {
        let config = VZVirtualMachineConfiguration()
        let loader = VZLinuxBootLoader(kernelURL: URL(fileURLWithPath: args[1]))
        loader.initialRamdiskURL = URL(fileURLWithPath: args[2])
        loader.commandLine = "console=hvc0 quiet panic=-1 rdinit=/init \(env["BS_KERNEL_ARGS"] ?? "")"
        config.bootLoader = loader
        guard let cpus = Int(env["BS_CPUS"] ?? ""), let memory = UInt64(env["BS_MEMORY_MIB"] ?? "") else { die("Missing resources") }
        config.cpuCount = cpus
        config.memorySize = memory << 20
        let fd = open(args[3], O_CREAT | O_EXCL | O_RDWR, 0o600)
        guard fd >= 0, ftruncate(fd, 96 << 30) == 0 else { die("Cannot create a scratch disk") }
        close(fd)
        for (path, name) in [(args[3], "bs-scratch"), ("store.raw", "bs-cache")] {
            let attachment = try VZDiskImageStorageDeviceAttachment(url: URL(fileURLWithPath: path), readOnly: false,
                                                                    cachingMode: .cached, synchronizationMode: .fsync)
            let disk = VZVirtioBlockDeviceConfiguration(attachment: attachment)
            disk.blockDeviceIdentifier = name
            config.storageDevices.append(disk)
        }
        let nic = VZVirtioNetworkDeviceConfiguration()
        nic.attachment = VZNATNetworkDeviceAttachment()
        nic.macAddress = reusableAddress()
        config.networkDevices = [nic]
        config.socketDevices = [VZVirtioSocketDeviceConfiguration()]
        config.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
        let console = VZVirtioConsoleDeviceSerialPortConfiguration()
        let output = Pipe()
        console.attachment = VZFileHandleSerialPortAttachment(fileHandleForReading: nil, fileHandleForWriting: output.fileHandleForWriting)
        config.serialPorts = [console]
        thread {
            while let line = readLine(from: output.fileHandleForReading.fileDescriptor) {
                print(line)
                if line.contains("Kernel panic") { DispatchQueue.main.async { self.finish(1) } }
            }
        }
        try config.validate()
        return config
    }

    func boot() {
        unlink(socketName)
        unlink(serviceName)
        unlink(layerName)
        guard let service = bindUnix(serviceName) else { die("Cannot create \(args[4])/\(serviceName)") }
        guard let fd = bindUnix(socketName), stat(socketName, &identity) == 0 else { die("Cannot create \(args[4])/\(socketName)") }
        do { machine = VZVirtualMachine(configuration: try configure()) } catch { print("builder: \(error)"); finish(1) }
        machine.delegate = self
        // Accept at once. Clients wait for the guest inside connect().
        if let layers = bindUnix(layerName) { listen(layers) { client in DispatchQueue.main.async { self.layer(client) } } }
        listen(service) { client in DispatchQueue.main.async { self.serve(client) } }
        listen(fd) { client in thread { self.accept(client) } }
        machine.start { result in
            if case .failure(let error) = result { print("builder: \(error)"); self.finish(1) }
            // Both files are open now. Unlinked, they vanish even if this process is killed.
            unlink(args[2])
            unlink(args[3])
            rmdir((args[2] as NSString).deletingLastPathComponent)
            self.watch()
            self.considerIdle()
        }
    }
}

func readLine(from fd: Int32) -> String? {
    var line = [UInt8]()
    var byte: UInt8 = 0
    while readSome(fd, &byte, 1) == 1 {
        if byte == 10 { return String(decoding: line, as: UTF8.self) }
        line.append(byte)
    }
    return line.isEmpty ? nil : String(decoding: line, as: UTF8.self)
}

extension DispatchTimeInterval {
    var seconds: Double {
        if case .nanoseconds(let n) = self { return Double(n) / 1e9 }
        return 0
    }
}

let builder = Builder()
var signals: [DispatchSourceSignal] = []
for number in [SIGTERM, SIGINT] {
    signal(number, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
    source.setEventHandler { builder.stop() }
    source.resume()
    signals.append(source)
}
// The guest clock stops while the Mac sleeps.
let clock = DispatchSource.makeTimerSource(queue: .main)
clock.schedule(deadline: .now() + 10, repeating: 10, leeway: .seconds(1))
clock.setEventHandler { builder.tick() }
clock.resume()
builder.boot()
dispatchMain()
