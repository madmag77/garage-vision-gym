import HealthKit
import os

/// The Siri start's ask to the Watch (spec 2026-12-03 §3): launch Spotter on the Watch into a strength workout. The
/// result is logged, never spoken. From the HomePod (the phone locked) it may fail or never answer; the Watch then
/// catches up when its app is next opened. The wait is bounded so the spoken answer is never held up by it.
enum WatchStarter {
  private static let log = Logger(subsystem: "spotter", category: "watch")

  /// Most the intent waits for HealthKit's answer. Core's start already took up to 4 s of Siri's 10.
  static let timeout: Duration = .seconds(2)

  static func startWorkout() async {
    guard HKHealthStore.isHealthDataAvailable() else { return }
    await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
      // Resumed once, by HealthKit's answer or by the timeout, whichever comes first.
      let pending = OSAllocatedUnfairLock<CheckedContinuation<Void, Never>?>(initialState: done)
      let finish: @Sendable () -> Void = { pending.withLock { $0.take() }?.resume() }

      HKHealthStore().startWatchApp(with: .spotterStrength) { started, error in
        if started {
          log.info("startWatchApp: the Watch is starting the workout")
        } else {
          log.error("startWatchApp failed: \(String(describing: error), privacy: .public)")
        }
        finish()
      }
      Task {
        try? await Task.sleep(for: timeout)
        finish()
      }
    }
  }
}
