import Darwin
import Foundation

/// Inspects active network interfaces to assist USB Tethering (172.20.10.x) configuration.
enum NetworkInfoHelper {
    struct InterfaceAddress: Identifiable, Hashable {
        let name: String
        let ip: String
        var id: String { "\(name):\(ip)" }
    }

    static func localIPv4Addresses() -> [InterfaceAddress] {
        var results: [InterfaceAddress] = []
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddr) == 0, let firstAddr = ifaddr else { return results }
        defer { freeifaddrs(ifaddr) }

        var ptr: UnsafeMutablePointer<ifaddrs>? = firstAddr
        while let current = ptr {
            let addr = current.pointee
            let family = addr.ifa_addr.pointee.sa_family
            if family == UInt8(AF_INET) {
                let name = String(cString: addr.ifa_name)
                var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
                if getnameinfo(
                    addr.ifa_addr,
                    socklen_t(addr.ifa_addr.pointee.sa_len),
                    &host,
                    socklen_t(host.count),
                    nil,
                    0,
                    NI_NUMERICHOST
                ) == 0 {
                    let ip = String(cString: host)
                    if !ip.hasPrefix("127.") {
                        results.append(InterfaceAddress(name: name, ip: ip))
                    }
                }
            }
            ptr = addr.ifa_next
        }
        return results
    }

    /// Returns the detected iPhone Personal Hotspot bridge IP (typically 172.20.10.1), if active.
    static func detectedUSBTetherGateway() -> String? {
        localIPv4Addresses().first(where: { $0.ip.hasPrefix("172.20.10.") })?.ip
    }

    /// On iPhone USB tethering, the phone holds 172.20.10.1 and Windows usually receives 172.20.10.2.
    static func suggestedUSBPCAddress() -> String? {
        if let local = detectedUSBTetherGateway(), local == "172.20.10.1" {
            return "172.20.10.2"
        }
        return "172.20.10.2"
    }
}
