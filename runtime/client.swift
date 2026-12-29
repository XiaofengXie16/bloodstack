import Darwin
import Foundation

func fail(_ message: String, code: Int32 = 125) -> Never {
    FileHandle.standardError.write(Data("bloodstack: \(message)\n".utf8))
    exit(code)
}

let args = Array(CommandLine.arguments.dropFirst())
let stopping = args == ["stop"]
let request: String
if stopping {
    request = "stop\n"
} else if args.first == "run" && args.count >= 2 {
    let words = args.dropFirst().map { "'" + $0.replacingOccurrences(of: "'", with: "'\\''") + "'" }
    request = Data(("exec " + words.joined(separator: " ")).utf8).base64EncodedString() + "\n"
    guard request.utf8.count <= 4096 else { fail("Command exceeds guest input limit", code: 2) }
} else {
    fail("Expected run COMMAND [ARG ...] or stop", code: 2)
}

let build = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath().deletingLastPathComponent()
let path = ProcessInfo.processInfo.environment["BS_SOCKET"] ?? build.appendingPathComponent("engine.sock").path
var address = sockaddr_un()
address.sun_family = sa_family_t(AF_UNIX)
address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
let bytes = path.utf8CString
guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { fail("Socket path too long") }
withUnsafeMutableBytes(of: &address.sun_path) { dest in
    bytes.withUnsafeBytes { dest.copyBytes(from: $0) }
}
signal(SIGPIPE, SIG_IGN)
alarm(30)
let fd = socket(AF_UNIX, SOCK_STREAM, 0)
guard fd >= 0 else { fail("Cannot create local socket") }
let connected = withUnsafePointer(to: &address) { ptr in
    ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) {
        connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
    }
}
guard connected == 0 else { fail("Cannot connect to VM. Start bloodstack vm serve first.") }
let stream = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
do {
    try stream.write(contentsOf: Data(request.utf8))
    var reply = Data()
    while let part = try stream.read(upToCount: 65536), !part.isEmpty {
        reply.append(part)
        guard reply.count <= 16 * 1024 * 1024 + 5 else { fail("Oversized response") }
    }
    alarm(0)
    if stopping && reply.isEmpty { exit(0) }
    let fields = reply.split(separator: 10, omittingEmptySubsequences: false)
    guard fields.count == 4, fields[3].isEmpty,
          let status = UInt8(String(decoding: fields[0], as: UTF8.self)),
          let out = Data(base64Encoded: Data(fields[1])),
          let err = Data(base64Encoded: Data(fields[2])) else { fail("Incomplete VM response") }
    try FileHandle.standardOutput.write(contentsOf: out)
    try FileHandle.standardError.write(contentsOf: err)
    exit(Int32(status))
} catch {
    fail(error.localizedDescription)
}
