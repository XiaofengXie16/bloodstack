import Foundation
import Virtualization

// Host side of the engine: owns the VM, the Docker socket and published ports.
func die(_ message: String) -> Never {
    FileHandle.standardError.write(Data("engine: \(message)\n".utf8))
    exit(1)
}

let args = CommandLine.arguments
guard args.count == 6 else { die("Usage: engine KERNEL RAMDISK DISK SOCKET SHARE") }
let socketPath = args[4]
let env = ProcessInfo.processInfo.environment
signal(SIGPIPE, SIG_IGN)

func writeAll(_ fd: Int32, _ data: UnsafeRawPointer, _ count: Int) -> Bool {
    var sent = 0
    while sent < count {
        let n = write(fd, data + sent, count - sent)
        if n < 0 && errno == EINTR { continue }
        if n <= 0 { return false }
        sent += n
    }
    return true
}

func readSome(_ fd: Int32, _ data: UnsafeMutableRawPointer, _ count: Int) -> Int {
    while true {
        let n = read(fd, data, count)
        if n < 0 && errno == EINTR { continue }
        return max(n, 0)
    }
}

// The vsock stream carries a big-endian length before each chunk and zero at the
// end, because the framework can lose a shutdown while data is still queued.
let chunk = 256 << 10

func toGuest(_ client: Int32, _ guest: Int32) {
    let buffer = UnsafeMutableRawPointer.allocate(byteCount: chunk + 4, alignment: 16)
    defer { buffer.deallocate() }
    while true {
        let n = readSome(client, buffer + 4, chunk)
        buffer.storeBytes(of: UInt32(n).bigEndian, as: UInt32.self)
        if !writeAll(guest, buffer, n + 4) { shutdown(client, SHUT_RDWR); return }
        if n == 0 { return }
    }
}

func toClient(_ guest: Int32, _ client: Int32) {
    let buffer = UnsafeMutableRawPointer.allocate(byteCount: chunk, alignment: 16)
    defer { buffer.deallocate() }
    var open = true
    while true {
        var got = 0
        while got < 4 {
            let n = readSome(guest, buffer + got, 4 - got)
            if n == 0 { shutdown(client, SHUT_RDWR); return }
            got += n
        }
        var left = Int(UInt32(bigEndian: buffer.load(as: UInt32.self)))
        if left == 0 { shutdown(client, SHUT_WR); return }
        while left > 0 {
            let n = readSome(guest, buffer, min(left, chunk))
            if n == 0 { shutdown(client, SHUT_RDWR); return }
            // A client that left early must not block the guest. Drain and discard.
            if open && !writeAll(client, buffer, n) { open = false; shutdown(client, SHUT_RDWR) }
            left -= n
        }
    }
}

func thread(_ body: @escaping () -> Void) {
    let t = Thread(block: body)
    t.stackSize = 256 << 10
    t.start()
}

func listen(_ fd: Int32, _ handle: @escaping (Int32) -> Void) {
    thread {
        while true {
            let client = accept(fd, nil, nil)
            if client < 0 {
                if errno == EINTR || errno == ECONNABORTED { continue }
                if errno == EMFILE { usleep(10000); continue }
                return
            }
            handle(client)
        }
    }
}

final class Engine: NSObject, VZVirtualMachineDelegate {
    var machine: VZVirtualMachine!
    var control: VZVirtioSocketConnection?
    var forwards: [UInt16: Int32] = [:]
    var stopping = false

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        if phase == .falling && !stopping {
            control = nil
            machine = nil
            publish([])
            phase = .asleep
            note("asleep")
            if clients > 0 { wake() }
            return
        }
        unlink(socketPath)
        exit(stopping ? 0 : 1)
    }
    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        unlink(socketPath)
        die("\(error)")
    }

    func connect(_ port: UInt32, _ done: @escaping (VZVirtioSocketConnection?) -> Void) {
        DispatchQueue.main.async {
            guard let device = self.machine?.socketDevices.first as? VZVirtioSocketDevice else { return done(nil) }
            device.connect(toPort: port) { result in
                if case .success(let c) = result { done(c) } else { done(nil) }
            }
        }
    }

    // The connection object owns its descriptor, so keep it until both directions finish.
    func relay(_ client: Int32, port: UInt32, prefix: String = "", tries: Int = 0, done: @escaping () -> Void = {}) {
        connect(port) { connection in
            guard let connection else {
                if tries > 0 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.02) {
                        self.relay(client, port: port, prefix: prefix, tries: tries - 1, done: done)
                    }
                } else { close(client); done() }
                return
            }
            let guest = connection.fileDescriptor
            thread {
                if !prefix.isEmpty { _ = prefix.withCString { write(guest, $0, strlen($0)) } }
                let group = DispatchGroup()
                group.enter()
                thread { toClient(guest, client); group.leave() }
                toGuest(client, guest)
                group.wait()
                close(client)
                DispatchQueue.main.async { connection.close(); done() }
            }
        }
    }

    func publish(_ wanted: Set<UInt16>) {
        for (port, fd) in forwards where !wanted.contains(port) {
            shutdown(fd, SHUT_RDWR)
            close(fd)
            forwards[port] = nil
        }
        for port in wanted where forwards[port] == nil {
            let fd = socket(AF_INET, SOCK_STREAM, 0)
            var yes: Int32 = 1
            setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, 4)
            var address = sockaddr_in()
            address.sin_family = sa_family_t(AF_INET)
            address.sin_port = port.bigEndian
            address.sin_addr.s_addr = inet_addr("127.0.0.1")
            let bound = withUnsafePointer(to: &address) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
            }
            guard bound == 0, Darwin.listen(fd, 256) == 0 else {
                FileHandle.standardError.write(Data("engine: port \(port) is already in use on this Mac\n".utf8))
                close(fd)
                continue
            }
            forwards[port] = fd
            listen(fd) { client in
                var yes: Int32 = 1
                setsockopt(client, IPPROTO_TCP, TCP_NODELAY, &yes, 4)
                self.relay(client, port: 2377, prefix: "\(port)\n")
            }
        }
    }

    func send(_ line: String) {
        guard let control else { return }
        _ = (line + "\n").withCString { write(control.fileDescriptor, $0, strlen($0)) }
    }
    func sendTime() { send("TIME \(Int64(Date().timeIntervalSince1970 * 1e9))") }

    func watch() {
        connect(2376) { connection in
            guard let connection else {
                if self.phase == .awake { DispatchQueue.main.asyncAfter(deadline: .now() + 0.02) { self.watch() } }
                return
            }
            self.control = connection
            self.sendTime()
            thread {
                var pending = Data()
                var buffer = [UInt8](repeating: 0, count: 65536)
                while true {
                    let n = read(connection.fileDescriptor, &buffer, buffer.count)
                    if n <= 0 { break }
                    pending.append(contentsOf: buffer[0..<n])
                    while let end = pending.firstIndex(of: 10) {
                        let words = String(decoding: pending[pending.startIndex..<end], as: UTF8.self).split(separator: " ")
                        pending = Data(pending[(end + 1)...])
                        if words.first == "STATE", words.count > 1, let count = Int(words[1]) {
                            let wanted = Set(words.dropFirst(2).compactMap { UInt16($0) })
                            DispatchQueue.main.async {
                                self.publish(wanted)
                                self.containers = count
                                self.considerSleep()
                            }
                        }
                    }
                }
            }
        }
    }

    // With no containers and no clients the VM is only a cost, so shut it down and
    // keep listening. The next Docker command boots it again.
    enum Phase { case awake, falling, asleep }
    var phase = Phase.asleep
    var containers = 1
    var clients = 0
    var idleTimer: DispatchWorkItem?
    let idleAfter = Double(env["BS_IDLE_SECONDS"] ?? "") ?? 300

    func note(_ state: String) {
        try? Data(state.utf8).write(to: URL(fileURLWithPath: socketPath).deletingLastPathComponent().appendingPathComponent("state"))
    }

    func considerSleep() {
        idleTimer?.cancel()
        guard idleAfter > 0, phase == .awake, containers == 0, clients == 0, !stopping else { return }
        let work = DispatchWorkItem {
            guard self.phase == .awake, self.containers == 0, self.clients == 0, !self.stopping else { return }
            self.phase = .falling
            self.send("SHUTDOWN")
        }
        idleTimer = work
        DispatchQueue.main.asyncAfter(deadline: .now() + idleAfter, execute: work)
    }

    func wake() {
        // While falling, guestDidStop boots again as soon as the disk is released.
        if phase == .asleep { start(ramdisk: env["BS_SMALL_RAMDISK"] ?? args[2]) }
    }

    func start(ramdisk: String) {
        do { machine = VZVirtualMachine(configuration: try configure(ramdisk)) } catch { die("\(error)") }
        machine.delegate = self
        phase = .awake
        containers = 1 // Unknown until the guest reports.
        machine.start { result in
            if case .failure(let error) = result { die("\(error)") }
            self.note("awake")
            self.watch()
        }
    }

    func stop() {
        if stopping { return }
        stopping = true
        if phase == .asleep { unlink(socketPath); exit(0) }
        send("SHUTDOWN")
        DispatchQueue.main.asyncAfter(deadline: .now() + 25) { die("Guest did not stop in time") }
    }

    func configure(_ ramdisk: String) throws -> VZVirtualMachineConfiguration {
        let config = VZVirtualMachineConfiguration()
        let loader = VZLinuxBootLoader(kernelURL: URL(fileURLWithPath: args[1]))
        loader.initialRamdiskURL = URL(fileURLWithPath: ramdisk)
        let share = Data(args[5].utf8).base64EncodedString()
        loader.commandLine = "console=hvc0 quiet panic=-1 rdinit=/init \(env["BS_KERNEL_ARGS"] ?? "") -- \(share)"
        config.bootLoader = loader
        guard let cpus = Int(env["BS_CPUS"] ?? ""), let memory = UInt64(env["BS_MEMORY_MIB"] ?? "") else { die("Missing resources") }
        config.cpuCount = cpus
        config.memorySize = memory << 20
        let attachment = try VZDiskImageStorageDeviceAttachment(url: URL(fileURLWithPath: args[3]), readOnly: false,
                                                                cachingMode: .cached, synchronizationMode: .fsync)
        let disk = VZVirtioBlockDeviceConfiguration(attachment: attachment)
        disk.blockDeviceIdentifier = "bs-data"
        config.storageDevices = [disk]
        let files = VZVirtioFileSystemDeviceConfiguration(tag: "share")
        files.share = VZSingleDirectoryShare(directory: VZSharedDirectory(url: URL(fileURLWithPath: args[5]), readOnly: false))
        config.directorySharingDevices = [files]
        if VZLinuxRosettaDirectoryShare.availability == .installed, let rosetta = try? VZLinuxRosettaDirectoryShare() {
            let device = VZVirtioFileSystemDeviceConfiguration(tag: "rosetta")
            device.share = rosetta
            config.directorySharingDevices.append(device)
        }
        let nic = VZVirtioNetworkDeviceConfiguration()
        nic.attachment = VZNATNetworkDeviceAttachment()
        config.networkDevices = [nic]
        config.socketDevices = [VZVirtioSocketDeviceConfiguration()]
        config.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
        let console = VZVirtioConsoleDeviceSerialPortConfiguration()
        console.attachment = VZFileHandleSerialPortAttachment(fileHandleForReading: nil, fileHandleForWriting: .standardOutput)
        config.serialPorts = [console]
        try config.validate()
        return config
    }

    func boot() {
        unlink(socketPath)
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let path = socketPath.utf8CString
        guard path.count <= MemoryLayout.size(ofValue: address.sun_path) else { die("Socket path too long") }
        withUnsafeMutableBytes(of: &address.sun_path) { dest in path.withUnsafeBytes { dest.copyBytes(from: $0) } }
        umask(0o177)
        let bound = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
        umask(0o077)
        guard bound == 0, Darwin.listen(fd, 256) == 0 else { die("Cannot create \(socketPath)") }
        listen(fd) { client in
            DispatchQueue.main.async {
                self.clients += 1
                self.idleTimer?.cancel()
                self.wake()
                self.relay(client, port: 2375, tries: 1500) {
                    self.clients -= 1
                    self.considerSleep()
                }
            }
        }
        start(ramdisk: args[2])
    }
}

var files = rlimit(rlim_cur: 10240, rlim_max: 10240)
setrlimit(RLIMIT_NOFILE, &files)
let engine = Engine()
var signals: [DispatchSourceSignal] = []
for number in [SIGTERM, SIGINT] {
    signal(number, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
    source.setEventHandler { engine.stop() }
    source.resume()
    signals.append(source)
}
// The guest clock stops while the Mac sleeps.
let clock = DispatchSource.makeTimerSource(queue: .main)
clock.schedule(deadline: .now() + 30, repeating: 30, leeway: .seconds(10))
clock.setEventHandler { engine.sendTime() }
clock.resume()
engine.boot()
dispatchMain()
