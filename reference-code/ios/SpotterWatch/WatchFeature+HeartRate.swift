import ComposableArchitecture
import Foundation

/// Heart rate (spec 2026-12-08-heart-rate-design.md §1): the health workout's readings are shown as "♥ 128" while they
/// are fresh, and sent to core at most once every 5 s, the newest first. Sent directly, not through the outbox: an
/// old heart rate is of no use, so a failed send is dropped. Only while the health workout runs and core shows its
/// session.
extension WatchFeature {
  /// At most one reading goes to core this often.
  static let heartRateEvery: Duration = .seconds(5)

  /// Shows `reading` until it is `HeartRates.fresh` old (one older already, or older than the one shown, is not
  /// shown), and sends it now or at the end of the cool-down.
  func heartRateRead(_ reading: HeartRate, _ state: inout State) -> Effect<Action> {
    var effects: [Effect<Action>] = []
    let age = max(0, date.now.timeIntervalSince(reading.at))
    if age <= HeartRates.fresh, reading.at >= (state.heartRate?.at ?? .distantPast) {
      state.heartRate = reading
      effects.append(.run { [clock] send in
        try await clock.sleep(for: .seconds(HeartRates.fresh - age))
        await send(.heartRateExpired)
      }
      .cancellable(id: CancelID.heartRateShown, cancelInFlight: true))
    }
    if reading.at > (state.heartRateUnsent?.at ?? .distantPast) { state.heartRateUnsent = reading }
    effects.append(sendHeartRate(&state))
    return .merge(effects)
  }

  /// Sends the newest unsent reading unless one went less than `heartRateEvery` ago, then cools down. Without a
  /// running health workout for core's open session the reading is dropped (a later one replaces it).
  func sendHeartRate(_ state: inout State) -> Effect<Action> {
    guard !state.heartRateCooling, let reading = state.heartRateUnsent else { return .none }
    state.heartRateUnsent = nil
    guard case .running = state.workout, state.route == .session, state.liveSession != nil else { return .none }
    state.heartRateCooling = true
    let post = Effect<Action>.run { [credentials, core] _ in
      guard let pair = credentials.load() else { return }
      do {
        try await core.sendHeartRate(pair, reading.bpm, reading.at)
      } catch {
        Self.log.debug("heart rate not sent: \(String(describing: error), privacy: .public)")  // the next comes in 5 s
      }
    }
    let cool = Effect<Action>.run { [clock] send in
      try await clock.sleep(for: Self.heartRateEvery)
      await send(.heartRateCooled)
    }
    .cancellable(id: CancelID.heartRateCooling, cancelInFlight: true)
    return .merge(post, cool)
  }
}
