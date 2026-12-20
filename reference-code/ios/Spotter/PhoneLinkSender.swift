import Foundation
import WatchConnectivity
import os

/// The iPhone's end of the credentials handoff: the latest `PhoneLink` context, pushed with
/// `updateApplicationContext` once WatchConnectivity is active and a paired Watch has the app. The Watch gets it when
/// its app next runs. Never logs the token.
final class PhoneLinkSender: NSObject, WCSessionDelegate, @unchecked Sendable {
  static let shared = PhoneLinkSender()

  private let log = Logger(subsystem: "spotter", category: "phone-link")
  private let lock = NSLock()
  private var latest: [String: Any]?

  func send(_ credentials: Credentials?) {
    guard WCSession.isSupported() else { return }
    lock.withLock { latest = PhoneLink.context(for: credentials) }
    let session = WCSession.default
    if session.activationState == .activated {
      push(session)
    } else {
      session.delegate = self
      session.activate()
    }
  }

  private func push(_ session: WCSession) {
    guard session.isPaired, session.isWatchAppInstalled, let context = lock.withLock({ latest }) else { return }
    do {
      try session.updateApplicationContext(context)
    } catch {
      log.error("couldn't hand the server to the Watch: \(error.localizedDescription, privacy: .public)")
    }
  }

  func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
    if state == .activated { push(session) }
  }

  /// The Watch app was installed (or the pairing changed) since: hand it the latest.
  func sessionWatchStateDidChange(_ session: WCSession) { push(session) }

  func sessionDidBecomeInactive(_ session: WCSession) {}

  /// Switching to another Watch: activate again for the new one.
  func sessionDidDeactivate(_ session: WCSession) { session.activate() }
}
