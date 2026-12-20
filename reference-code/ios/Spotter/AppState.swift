import ComposableArchitecture
import Foundation

/// Everything the app shows, as one value. The token is never here: `connection` has the server and the token's
/// last 4 characters, and effects read the token from the Keychain when they need it.
@ObservableState
struct AppState: Equatable {
  enum Route: Equatable {
    /// The first frame, before the Keychain has been read.
    case launching
    case setup
    case session
  }

  enum Link: Equatable {
    case offline
    case connecting
    case live
    case reconnecting
  }

  /// The session screen's tabs.
  enum Tab: Equatable {
    case workout, history, progress
  }

  var route: Route = .launching
  var tab: Tab = .workout
  var connection: Connection?
  /// The latest snapshot from core, exactly as core sent it. It stays on screen while reconnecting.
  var live: LiveState?
  var link: Link = .offline
  /// Core's clock minus this phone's, from the latest snapshot: timers count on core's clock.
  var clockOffset: TimeInterval = 0
  var lastSession: LastSessionInfo?
  /// Present while the setup screen is.
  var setup: SetupFeature.State?
  /// The weight the ± buttons last asked for, while core has not answered yet: the next tap steps from it, and the
  /// screen can show it. nil when nothing is pending.
  var pendingWeightKg: Double?
  /// The weight whose request is on its way to core. Weight requests go one at a time.
  var sendingWeightKg: Double?
  /// The scene really went to the background and has not come back yet. Control Center and Notification Center only
  /// make it inactive, which must not drop the live connection.
  var wasBackgrounded = false
  var confirmingEnd = false
  var choosingExercise = false
  /// The manual-set sheet (spec 2026-12-08 §2), from Start set until Done.
  var manualSheet: ManualSheet?
  /// The History tab.
  var history = HistoryFeature.State()
  /// The Progress tab.
  var progress = ProgressFeature.State()
  /// Why the last button didn't work, shown for a few seconds.
  var failure: String?
}

/// What the manual-set sheet shows.
enum ManualSheet: Equatable {
  /// Follows the live view: the set in progress (timer, End set), or the weight and Start set.
  case set
  /// After End: the number core saved, to correct.
  case entry(ManualEntry)
}

/// The last workout's date and length, shown when no workout is running.
struct LastSessionInfo: Equatable, Sendable {
  var startedAt: Date
  /// nil while that workout has no end time.
  var minutes: Int?

  init(startedAt: Date, minutes: Int?) {
    self.startedAt = startedAt
    self.minutes = minutes
  }

  init?(_ summary: SessionSummary) {
    guard let startedAt = Timestamp.date(summary.startedAt) else { return nil }
    self.init(startedAt: startedAt, minutes: Timestamp.minutes(from: summary.startedAt, to: summary.endedAt))
  }
}
