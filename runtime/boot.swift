import Foundation
import Virtualization

final class Guest: NSObject, VZVirtualMachineDelegate {
    let heavy = [6, 7].contains(CommandLine.arguments.count) && CommandLine.arguments[3] == "--heavy"
    let serving = CommandLine.arguments.count >= 4 && CommandLine.arguments[3] == "--serve"
    let start = DispatchTime.now().uptimeNanoseconds
    let profiling = ProcessInfo.processInfo.environment["BS_PROFILE"] == "1"
    func mark(_ label: String) {
        if profiling {
            let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
            FileHandle.standardError.write(Data("\(label) \(ms) ms\n".utf8))
        }
    }
    var machine: VZVirtualMachine!
    let consoleLog = Pipe()
    let drain = DispatchGroup()
    var result: Int32 = 125

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        mark("stopped")
        if serving || heavy { exit(0) }
        consoleLog.fileHandleForWriting.closeFile()
        drain.notify(queue: .main) { exit(self.result) }
    }

    // Keep only the final status line. Forward earlier output while the VM runs.
    func readConsole() {
        var first = true
        var tail = Data()
        let output = FileHandle.standardOutput
        while true {
            let chunk = consoleLog.fileHandleForReading.availableData
            if chunk.isEmpty { break }
            if first { mark("first output"); first = false }
            tail.append(chunk)
            if tail.count > 64 {
                output.write(tail.dropLast(64))
                tail = Data(tail.suffix(64))
            }
        }
        let marker = Data("\nBS_EXIT=".utf8)
        if let range = tail.range(of: marker, options: .backwards),
           let code = UInt8(String(decoding: tail[range.upperBound...], as: UTF8.self)
                .trimmingCharacters(in: .newlines)) {
            output.write(tail[..<range.lowerBound])
            result = Int32(code)
        } else {
            output.write(tail)
        }
    }
    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        fail(error)
    }
    func fail(_ error: Error) -> Never {
        FileHandle.standardError.write(Data("\(error)\n".utf8))
        exit(1)
    }

    func boot() throws {
        let args = CommandLine.arguments
        guard args.count >= 4 else {
            print("Usage: boot KERNEL INITRAMFS COMMAND [ARG ...]")
            exit(2)
        }
        let words = args.dropFirst(3).map { "'" + $0.replacingOccurrences(of: "'", with: "'\\''") + "'" }
        let script = "exec " + words.joined(separator: " ")
        let payload = Data(script.utf8).base64EncodedString()
        guard serving || payload.count <= 1500 else { exit(2) }
        let config = VZVirtualMachineConfiguration()
        let extra = ProcessInfo.processInfo.environment["BS_KERNEL_ARGS"].map { " " + $0 } ?? ""
        let loader = VZLinuxBootLoader(kernelURL: URL(fileURLWithPath: args[1]))
        loader.initialRamdiskURL = URL(fileURLWithPath: args[2])
        loader.commandLine = "console=hvc0 quiet panic=-1 rdinit=/init -- \(payload)"
        if serving {
            guard args.count == 9 else { exit(2) }
            loader.commandLine = "console=hvc0 quiet panic=-1 rdinit=/init\(extra) -- serve \(args[4]) \(args[6]) \(args[7]) \(args[8])"
            if args[4] != "none" {
                let device = VZVirtioFileSystemDeviceConfiguration(tag: "project")
                let directory = VZSharedDirectory(url: URL(fileURLWithPath: args[5]), readOnly: args[4] != "rw")
                device.share = VZSingleDirectoryShare(directory: directory)
                config.directorySharingDevices = [device]
            }
            if args[6] == "nat" {
                let nic = VZVirtioNetworkDeviceConfiguration()
                nic.attachment = VZNATNetworkDeviceAttachment()
                nic.macAddress = reusableAddress()
                config.networkDevices = [nic]
            }
        }
        if heavy {
            // The benchmark VM only receives a newly allocated disposable disk.
            let disk = URL(fileURLWithPath: args[5])
            let fd = open(disk.path, O_CREAT | O_EXCL | O_RDWR, 0o600)
            guard fd >= 0, ftruncate(fd, 96 * 1024 * 1024 * 1024) == 0 else { exit(2) }
            close(fd)
            let storage = try VZDiskImageStorageDeviceAttachment(url: disk, readOnly: false, cachingMode: .cached, synchronizationMode: .fsync)
            let scratch = VZVirtioBlockDeviceConfiguration(attachment: storage)
            scratch.blockDeviceIdentifier = "bs-scratch"
            config.storageDevices = [scratch]
            // The launcher holds an exclusive lock on this disk. It keeps BuildKit's store between builds.
            if let cache = ProcessInfo.processInfo.environment["BS_CACHE_DISK"] {
                let store = try VZDiskImageStorageDeviceAttachment(url: URL(fileURLWithPath: cache), readOnly: false, cachingMode: .cached, synchronizationMode: .fsync)
                let device = VZVirtioBlockDeviceConfiguration(attachment: store)
                device.blockDeviceIdentifier = "bs-cache"
                config.storageDevices.append(device)
            }
            let sources = VZVirtioFileSystemDeviceConfiguration(tag: "sources")
            sources.share = VZSingleDirectoryShare(directory: VZSharedDirectory(
                url: URL(fileURLWithPath: args[4]), readOnly: true))
            config.directorySharingDevices = [sources]
            if args.count == 7 {
                let output = VZVirtioFileSystemDeviceConfiguration(tag: "output")
                output.share = VZSingleDirectoryShare(directory: VZSharedDirectory(
                    url: URL(fileURLWithPath: args[6]), readOnly: false))
                config.directorySharingDevices.append(output)
            }
            let nic = VZVirtioNetworkDeviceConfiguration()
            nic.attachment = VZNATNetworkDeviceAttachment()
            nic.macAddress = reusableAddress()
            config.networkDevices = [nic]
            loader.commandLine = "console=hvc0 quiet panic=-1 rdinit=/init" + extra
        }
        config.bootLoader = loader
        let env = ProcessInfo.processInfo.environment
        let defaultMemory = serving && args[7] == "image" ? "1024" : "512"
        guard let cpus = Int(env["BS_CPUS"] ?? "1"), cpus > 0,
              let memory = UInt64(env["BS_MEMORY_MIB"] ?? defaultMemory),
              memory > 0, memory <= VZVirtualMachineConfiguration.maximumAllowedMemorySize / 1048576
        else { print("Invalid BS_CPUS or BS_MEMORY_MIB"); exit(2) }
        config.cpuCount = cpus
        config.memorySize = memory * 1048576
        let console = VZVirtioConsoleDeviceSerialPortConfiguration()
        console.attachment = VZFileHandleSerialPortAttachment(fileHandleForReading: serving ? .standardInput : nil,
                                                             fileHandleForWriting: (serving || heavy) ? .standardOutput : consoleLog.fileHandleForWriting)
        config.serialPorts = [console]
        config.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
        try config.validate()
        mark("validated")
        machine = VZVirtualMachine(configuration: config)
        machine.delegate = self
        if !serving && !heavy { DispatchQueue.global().async(group: drain) { self.readConsole() } }
        mark("configured")
        machine.start { result in
            self.mark("started")
            if case .failure(let error) = result { self.fail(error) }
        }
        if !serving && !heavy { DispatchQueue.main.asyncAfter(deadline: .now() + 20) { exit(124) } }
    }
}
let guest = Guest()
do { try guest.boot() } catch { guest.fail(error) }
dispatchMain()
