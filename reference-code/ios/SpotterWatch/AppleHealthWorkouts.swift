import ComposableArchitecture
import Foundation
import HealthKit
import os

extension HealthWorkoutClient: DependencyKey {
  static let liveValue = HealthWorkoutClient(
    start: { try await AppleHealthWorkouts.shared.start(at: $0) },
    finish: { try await AppleHealthWorkouts.shared.finish(at: $0, sessionId: $1) },
    savedHeartRates: { try await AppleHealthWorkouts.shared.savedHeartRates(of: $0) },
    heartRates: { AppleHealthWorkouts.shared.heartRates() })
}

/// Apple Health's workout: one `HKWorkoutSession` with its live builder, heart rate and active energy from the
/// Watch's sensors; the heart rate also goes to whoever listens (`heartRates`). Core gets it as provider
/// `apple_health` with the workout's UUID.
final class AppleHealthWorkouts: NSObject, HKWorkoutSessionDelegate, HKLiveWorkoutBuilderDelegate,
  @unchecked Sendable {
  static let shared = AppleHealthWorkouts()
  static let provider = "apple_health"

  private let store = HKHealthStore()
  private let log = Logger(subsystem: "spotter", category: "workout")
  private let lock = NSLock()
  private var session: HKWorkoutSession?
  private var builder: HKLiveWorkoutBuilder?
  /// Whoever listens to the heart rate (`heartRates()`), by listener.
  private var listeners: [UUID: AsyncStream<HeartRate>.Continuation] = [:]

  func start(at date: Date) async throws {
    guard HKHealthStore.isHealthDataAvailable() else { throw HealthWorkoutError.failed("Health is not available") }
    if lock.withLock({ self.session != nil }) { return }
    let read: Set<HKObjectType> = [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)]
    try await store.requestAuthorization(toShare: [HKObjectType.workoutType()], read: read)
    guard store.authorizationStatus(for: HKObjectType.workoutType()) == .sharingAuthorized else {
      throw HealthWorkoutError.denied
    }
    let configuration = HKWorkoutConfiguration.spotterStrength
    let session = try HKWorkoutSession(healthStore: store, configuration: configuration)
    let builder = session.associatedWorkoutBuilder()
    builder.dataSource = HKLiveWorkoutDataSource(healthStore: store, workoutConfiguration: configuration)
    session.delegate = self
    builder.delegate = self
    lock.withLock {
      self.session = session
      self.builder = builder
    }
    session.startActivity(with: date)
    do {
      try await builder.beginCollection(at: date)
    } catch {
      session.end()
      lock.withLock {
        self.session = nil
        self.builder = nil
      }
      throw HealthWorkoutError.failed(String(describing: error))
    }
    log.info("Health workout started")
  }

  func finish(at date: Date, sessionId: String?) async throws -> HealthWorkoutRef {
    guard let (session, builder) = lock.withLock({ () -> (HKWorkoutSession, HKLiveWorkoutBuilder)? in
      guard let session, let builder else { return nil }
      return (session, builder)
    }) else { throw HealthWorkoutError.notRunning }
    lock.withLock {
      self.session = nil
      self.builder = nil
    }
    session.stopActivity(with: date)
    session.end()
    try await builder.endCollection(at: date)
    if let sessionId {
      try await builder.addMetadata([HKMetadataKeyExternalUUID: sessionId])
    }
    guard let workout = try await builder.finishWorkout() else { throw HealthWorkoutError.failed("no workout was saved") }
    log.info("Health workout saved")
    return HealthWorkoutRef(provider: Self.provider, id: workout.uuid.uuidString,
                            during: DateInterval(start: workout.startDate, end: workout.endDate))
  }

  /// Every heart-rate reading Apple Health has for the workout's time. The series query reads one by one the beats that
  /// HealthKit may have joined into one sample. By the workout's times, not by looking the workout up: that would need
  /// one more permission.
  func savedHeartRates(of ref: HealthWorkoutRef) async throws -> [HeartRate] {
    guard ref.provider == Self.provider, let during = ref.during else {
      throw HealthWorkoutError.failed("not an Apple Health workout with its times")
    }
    let samples = HKQuery.predicateForSamples(withStart: during.start, end: during.end)
    let series = HKQuantitySeriesSampleQueryDescriptor(
      predicate: .quantitySample(type: HKQuantityType(.heartRate), predicate: samples),
      options: .orderByQuantitySampleStartDate)
    let perMinute = HKUnit.count().unitDivided(by: .minute())
    var readings: [HeartRate] = []
    for try await beat in series.results(for: store) {
      readings.append(HeartRate(bpm: Int(beat.quantity.doubleValue(for: perMinute).rounded()), at: beat.dateInterval.end))
    }
    return readings.sorted { $0.at < $1.at }
  }

  func workoutSession(_ workoutSession: HKWorkoutSession, didChangeTo toState: HKWorkoutSessionState,
                      from fromState: HKWorkoutSessionState, date: Date) {}

  func workoutSession(_ workoutSession: HKWorkoutSession, didFailWithError error: Error) {
    log.error("Health workout failed: \(error.localizedDescription, privacy: .public)")
  }

  /// Every heart-rate reading from now on, for as long as the stream is kept.
  func heartRates() -> AsyncStream<HeartRate> {
    let (stream, continuation) = AsyncStream.makeStream(of: HeartRate.self, bufferingPolicy: .bufferingNewest(1))
    let id = UUID()
    lock.withLock { listeners[id] = continuation }
    continuation.onTermination = { [weak self] _ in
      guard let self else { return }
      self.lock.withLock { _ = self.listeners.removeValue(forKey: id) }
    }
    return stream
  }

  /// The live builder collected samples: for heart rate, its most recent reading in count/min, dated by the
  /// statistics' end date (heart-rate spec §1).
  func workoutBuilder(_ workoutBuilder: HKLiveWorkoutBuilder, didCollectDataOf collectedTypes: Set<HKSampleType>) {
    let type = HKQuantityType(.heartRate)
    guard collectedTypes.contains(type), let statistics = workoutBuilder.statistics(for: type),
          let quantity = statistics.mostRecentQuantity() else { return }
    let bpm = quantity.doubleValue(for: HKUnit.count().unitDivided(by: .minute()))
    let reading = HeartRate(bpm: Int(bpm.rounded()), at: statistics.endDate)
    for listener in lock.withLock({ Array(listeners.values) }) { listener.yield(reading) }
  }

  func workoutBuilderDidCollectEvent(_ workoutBuilder: HKLiveWorkoutBuilder) {}
}
