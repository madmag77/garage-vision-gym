import XCTest

/// What the Watch keeps until core answers again: a session it ended offline, and health workouts core has not
/// stored. It lives in UserDefaults, so a relaunch does not lose it.
final class OutboxTests: XCTestCase {
  private let suite = "OutboxTests"

  override func tearDown() {
    UserDefaults().removePersistentDomain(forName: suite)
  }

  func testItSurvivesARelaunch() {
    let defaults = UserDefaults(suiteName: suite)!
    var box = Outbox()
    box.endSession = "w1"
    box.healthWorkouts = ["w0": HealthWorkoutRef(provider: "apple_health", id: "00000000-0000-0000-0000-0000000000AA")]
    OutboxClient.live(defaults).save(box)
    XCTAssertEqual(OutboxClient.live(UserDefaults(suiteName: suite)!).load(), box)
  }

  func testNothingStoredIsAnEmptyOutbox() {
    XCTAssertEqual(OutboxClient.live(UserDefaults(suiteName: suite)!).load(), Outbox())
  }

  func testUnreadableDataIsAnEmptyOutbox() {
    let defaults = UserDefaults(suiteName: suite)!
    defaults.set(Data("nope".utf8), forKey: OutboxClient.key)
    XCTAssertEqual(OutboxClient.live(defaults).load(), Outbox())
  }
}
