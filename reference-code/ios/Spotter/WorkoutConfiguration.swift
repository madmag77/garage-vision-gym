import HealthKit

extension HKWorkoutConfiguration {
  /// Spotter's workouts in Health: indoor strength training. The Watch runs it; the iPhone's Siri start asks the Watch
  /// to (`startWatchApp`).
  static var spotterStrength: HKWorkoutConfiguration {
    let configuration = HKWorkoutConfiguration()
    configuration.activityType = .traditionalStrengthTraining
    configuration.locationType = .indoor
    return configuration
  }
}
