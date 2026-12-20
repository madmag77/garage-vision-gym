import ComposableArchitecture
import Foundation

/// The credentials the iPhone sends (PhoneLink.swift): the last one sent before this launch first, then each new one.
@DependencyClient
struct WatchLinkClient: Sendable {
  var updates: @Sendable () -> AsyncStream<CredentialsUpdate> = { AsyncStream { $0.finish() } }
}

extension WatchLinkClient: TestDependencyKey {
  static let testValue = WatchLinkClient()
}

extension DependencyValues {
  var watchLinkClient: WatchLinkClient {
    get { self[WatchLinkClient.self] }
    set { self[WatchLinkClient.self] = newValue }
  }
}
