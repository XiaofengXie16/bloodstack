import Foundation

// Stream helpers shared by the Docker engine and the builder.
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
    // The framework's sockets hold 8 KiB by default. Its end is out of reach, but ours decides how much we can send ahead.
    var ahead: Int32 = 1 << 20
    setsockopt(guest, SOL_SOCKET, SO_SNDBUF, &ahead, 4)
    let buffer = UnsafeMutableRawPointer.allocate(byteCount: chunk + 4, alignment: 16)
    defer { buffer.deallocate() }
    while true {
        let n = readSome(client, buffer + 4, chunk)
        buffer.storeBytes(of: UInt32(n).bigEndian, as: UInt32.self)
        if !writeAll(guest, buffer, n + 4) { shutdown(client, SHUT_RDWR); return }
        if n == 0 { return }
    }
}

/// `join` collects small reads into one write. It helps a TCP client. A Unix socket holds only 8 KiB,
/// so there a large write waits for the client while nothing is read from the guest.
func toClient(_ guest: Int32, _ client: Int32, join: Bool = false) {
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
            let part = min(left, join ? 128 << 10 : chunk)
            var n = readSome(guest, buffer, part)
            if n == 0 { shutdown(client, SHUT_RDWR); return }
            // The guest has already sent the whole chunk, so this never waits for a slow stream.
            while join && n < part {
                let more = readSome(guest, buffer + n, part - n)
                if more == 0 { break }
                n += more
            }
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

/// Listen on a Unix socket that only this user can open. Returns nil if the path is too long or taken.
func bindUnix(_ path: String) -> Int32? {
    var address = sockaddr_un()
    address.sun_family = sa_family_t(AF_UNIX)
    let bytes = path.utf8CString
    guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { return nil }
    withUnsafeMutableBytes(of: &address.sun_path) { dest in bytes.withUnsafeBytes { dest.copyBytes(from: $0) } }
    let fd = socket(AF_UNIX, SOCK_STREAM, 0)
    umask(0o177)
    let bound = withUnsafePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
    }
    umask(0o077)
    guard bound == 0, Darwin.listen(fd, 256) == 0 else { close(fd); return nil }
    return fd
}
