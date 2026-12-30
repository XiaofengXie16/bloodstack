import Foundation
import Virtualization

// macOS keeps the address of every VM network card it has seen for an hour and has only
// about 250 of them. Reuse a few cards, or frequent builds use up all addresses.
// The lock lasts as long as this process, so two running VMs never share a card.
func reusableAddress() -> VZMACAddress {
    let env = ProcessInfo.processInfo.environment
    let folder = env["BS_NET_DIR"].map { URL(fileURLWithPath: $0) }
        ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Caches/bloodstack/network")
    try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    for slot in 0..<64 {
        let fd = open(folder.appendingPathComponent("card\(slot)").path, O_RDWR | O_CREAT | O_CLOEXEC, 0o600)
        if fd < 0 { break }
        if flock(fd, LOCK_EX | LOCK_NB) != 0 { close(fd); continue }
        var bytes = [UInt8](repeating: 0, count: 17)
        if pread(fd, &bytes, 17, 0) == 17, let address = VZMACAddress(string: String(decoding: bytes, as: UTF8.self)),
           address.isLocallyAdministeredAddress, address.isUnicastAddress {
            return address
        }
        let address = VZMACAddress.randomLocallyAdministered()
        ftruncate(fd, 0)
        _ = pwrite(fd, address.string, 17, 0)
        return address
    }
    return .randomLocallyAdministered()
}
