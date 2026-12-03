import AppIntents
import AppKit
import Darwin
import Foundation
import SwiftUI

struct PlaySavedAnnouncements: AppIntent {
    static let title: LocalizedStringResource = "Play Saved Announcements"
    static let description = IntentDescription("Plays the enabled announcements in Caelus in their saved order.")
    static let openAppWhenRun = false

    func perform() async throws -> some IntentResult {
        try await Task.detached { try CaelusPlayback.request() }.value
        return .result()
    }
}

@main
struct CaelusShortcuts: App {
    @NSApplicationDelegateAdaptor(CaelusShortcutDelegate.self) private var delegate

    var body: some Scene {
        Settings { EmptyView() }
    }
}

final class CaelusShortcutDelegate: NSObject, NSApplicationDelegate {
    func application(_ application: NSApplication, open urls: [URL]) {
        guard urls.contains(where: { $0.absoluteString == "caelus-shortcuts://play-announcements" }) else { return }
        Task {
            do {
                try await Task.detached { try CaelusPlayback.request() }.value
            } catch CaelusPlayback.Failure.busy {
                // A previous request is already playing the same saved announcements.
            } catch {
                let alert = NSAlert()
                alert.messageText = "Caelus Announcements"
                alert.informativeText = error.localizedDescription
                alert.runModal()
            }
        }
    }
}

enum CaelusPlayback {
    enum Failure: LocalizedError {
        case unavailable, voiceDisabled, noAnnouncements, busy, unknown

        var errorDescription: String? {
            switch self {
            case .unavailable: return "Open Caelus on this Mac and try again."
            case .voiceDisabled: return "Enable a voice in Caelus Forecast settings."
            case .noAnnouncements: return "There are no enabled announcements in Caelus."
            case .busy: return "Caelus announcements are already queued or playing."
            case .unknown: return "Caelus could not queue the announcements."
            }
        }
    }

    static func request() throws {
        let path = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".caelus/announcements.sock").path
        var address = sockaddr_un()
        let bytes = Array(path.utf8CString)
        guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { throw Failure.unavailable }
        address.sun_family = sa_family_t(AF_UNIX)
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        withUnsafeMutableBytes(of: &address.sun_path) { buffer in
            bytes.withUnsafeBytes { buffer.copyBytes(from: $0) }
        }
        let handle = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard handle >= 0 else { throw Failure.unavailable }
        defer { Darwin.close(handle) }
        var noSignal: Int32 = 1
        var timeout = timeval(tv_sec: 3, tv_usec: 0)
        guard setsockopt(handle, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout.size(ofValue: noSignal))) == 0,
              setsockopt(handle, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout.size(ofValue: timeout))) == 0 else {
            throw Failure.unavailable
        }
        let connection = withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(handle, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard connection == 0 else { throw Failure.unavailable }
        let command = Array("play\n".utf8)
        guard command.withUnsafeBytes({ Darwin.send(handle, $0.baseAddress, $0.count, 0) }) == command.count else {
            throw Failure.unavailable
        }
        var response = [UInt8]()
        while response.count < 32 {
            var byte: UInt8 = 0
            guard Darwin.recv(handle, &byte, 1, 0) == 1 else { throw Failure.unavailable }
            if byte == 10 { break }
            response.append(byte)
        }
        switch String(decoding: response, as: UTF8.self) {
        case "queued": return
        case "voice-disabled": throw Failure.voiceDisabled
        case "no-announcements": throw Failure.noAnnouncements
        case "busy": throw Failure.busy
        default: throw Failure.unknown
        }
    }
}
