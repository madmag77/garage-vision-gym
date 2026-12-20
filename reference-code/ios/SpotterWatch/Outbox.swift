import ComposableArchitecture
import Foundation

/// What core has not been told yet (spec 2026-12-03 §3, Ending).
struct Outbox: Codable, Equatable, Sendable {
  /// A session the Watch ended while core could not be reached. Its end is sent once core answers, if it is still
  /// open then; a session core already closed is forgotten.
  var endSession: String?
  /// Saved health workouts core has not stored, by server session id.
  var healthWorkouts: [String: HealthWorkoutRef] = [:]
}

@DependencyClient
struct OutboxClient: Sendable {
  var load: @Sendable () -> Outbox = { Outbox() }
  var save: @Sendable (_ outbox: Outbox) -> Void
}

extension OutboxClient: DependencyKey {
  static let key = "spotter.outbox"

  /// The JSON of the outbox under `key`. Nothing in it is secret: session ids and workout ids.
  static func live(_ defaults: UserDefaults) -> OutboxClient {
    nonisolated(unsafe) let defaults = defaults
    return OutboxClient(
      load: {
        guard let data = defaults.data(forKey: key) else { return Outbox() }
        return (try? JSONDecoder().decode(Outbox.self, from: data)) ?? Outbox()
      },
      save: { outbox in
        defaults.set(try? JSONEncoder().encode(outbox), forKey: key)
      })
  }

  static let liveValue = OutboxClient.live(.standard)
  static let testValue = OutboxClient(load: { Outbox() }, save: { _ in })
}

extension DependencyValues {
  var outboxClient: OutboxClient {
    get { self[OutboxClient.self] }
    set { self[OutboxClient.self] = newValue }
  }
}
