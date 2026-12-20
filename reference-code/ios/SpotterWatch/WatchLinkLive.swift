import ComposableArchitecture
import Foundation
import WatchConnectivity

extension WatchLinkClient: DependencyKey {
  static let liveValue = WatchLinkClient(updates: { WatchLink.shared.updates() })
}

/// WatchConnectivity on the Watch: reads the application context the iPhone last sent, then each new one.
final class WatchLink: NSObject, WCSessionDelegate, @unchecked Sendable {
  static let shared = WatchLink()

  private let lock = NSLock()
  private var continuation: AsyncStream<CredentialsUpdate>.Continuation?

  func updates() -> AsyncStream<CredentialsUpdate> {
    AsyncStream { continuation in
      lock.withLock { self.continuation = continuation }
      guard WCSession.isSupported() else { return }
      let session = WCSession.default
      session.delegate = self
      if session.activationState == .activated {
        yield(session.receivedApplicationContext)
      } else {
        session.activate()
      }
    }
  }

  private func yield(_ context: [String: Any]) {
    guard let update = PhoneLink.update(from: context) else { return }
    _ = lock.withLock { continuation?.yield(update) }
  }

  func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
    if state == .activated { yield(session.receivedApplicationContext) }
  }

  func session(_ session: WCSession, didReceiveApplicationContext context: [String: Any]) {
    yield(context)
  }
}
