import AppIntents

// The six Siri commands. Each runs in the background (`supportedModes = .background`), reads the credentials, calls core
// through `IntentRunner`, and answers with one spoken sentence. None goes through the TCA store. They are allowed
// while the phone is locked: the HomePod runs them on a phone in a pocket, and the Keychain item is readable after
// the first unlock.

extension IntentRunner {
  /// A 4 s client, not the app's 8 s one: Siri gives up after about 10 s and "done" makes up to three calls.
  static let live = IntentRunner(credentials: { CredentialsClient.liveValue.load() },
                                 core: CoreClient.live(timeout: IntentRunner.siriTimeout, via: "siri"),
                                 startWatchWorkout: { await WatchStarter.startWorkout() })
}

/// One spoken sentence, as the intent's dialog.
private func spoken(_ sentence: String) -> some IntentResult & ProvidesDialog {
  .result(dialog: IntentDialog("\(sentence)"))
}

struct StartWorkoutIntent: AppIntent {
  static let title: LocalizedStringResource = "Start a workout"
  static let description = IntentDescription("Starts a workout on the gym server.")
  static let supportedModes: IntentModes = .background
  static let authenticationPolicy: IntentAuthenticationPolicy = .alwaysAllowed

  func perform() async throws -> some IntentResult & ProvidesDialog {
    spoken(try await IntentRunner.live.startWorkout())
  }
}

struct ChooseExerciseIntent: AppIntent {
  static let title: LocalizedStringResource = "Choose an exercise"
  static let description = IntentDescription("Switches the workout to an exercise.")
  static let supportedModes: IntentModes = .background
  static let authenticationPolicy: IntentAuthenticationPolicy = .alwaysAllowed

  @Parameter(title: "Exercise", requestValueDialog: IntentDialog("Which exercise?"))
  var exercise: Exercise

  func perform() async throws -> some IntentResult & ProvidesDialog {
    spoken(try await IntentRunner.live.chooseExercise(exercise))
  }
}

struct EndSetIntent: AppIntent {
  static let title: LocalizedStringResource = "End set"
  static let description = IntentDescription("Saves the set in progress.")
  static let supportedModes: IntentModes = .background
  static let authenticationPolicy: IntentAuthenticationPolicy = .alwaysAllowed

  func perform() async throws -> some IntentResult & ProvidesDialog {
    spoken(try await IntentRunner.live.endSet())
  }
}

struct StartSetIntent: AppIntent {
  static let title: LocalizedStringResource = "Start set"
  static let description = IntentDescription("Starts a set of an exercise the cameras don't count, like a farmer's walk.")
  static let supportedModes: IntentModes = .background
  static let authenticationPolicy: IntentAuthenticationPolicy = .alwaysAllowed

  func perform() async throws -> some IntentResult & ProvidesDialog {
    spoken(try await IntentRunner.live.startSet())
  }
}

struct SetWeightIntent: AppIntent {
  static let title: LocalizedStringResource = "Change weight"
  static let description = IntentDescription("Sets the weight for the set in progress, or the next set.")
  static let supportedModes: IntentModes = .background
  static let authenticationPolicy: IntentAuthenticationPolicy = .alwaysAllowed

  @Parameter(title: "Kilos", requestValueDialog: IntentDialog("How many kilos?"))
  var kilos: Double

  func perform() async throws -> some IntentResult & ProvidesDialog {
    spoken(try await IntentRunner.live.setWeight(kilos))
  }
}

struct EndWorkoutIntent: AppIntent {
  static let title: LocalizedStringResource = "End workout"
  static let description = IntentDescription("Ends the workout and says what was done.")
  static let supportedModes: IntentModes = .background
  static let authenticationPolicy: IntentAuthenticationPolicy = .alwaysAllowed

  func perform() async throws -> some IntentResult & ProvidesDialog {
    spoken(try await IntentRunner.live.endWorkout())
  }
}

/// The built-in App Shortcuts: they work as soon as the app is installed. Every phrase contains the app's name.
struct SpotterShortcuts: AppShortcutsProvider {
  static var appShortcuts: [AppShortcut] {
    AppShortcut(
      intent: StartWorkoutIntent(),
      phrases: [
        "\(.applicationName) start a workout",
        "Start a workout with \(.applicationName)",
        "\(.applicationName) start",
      ],
      shortTitle: "Start workout",
      systemImageName: "figure.strengthtraining.traditional")
    AppShortcut(
      intent: ChooseExerciseIntent(),
      phrases: [
        "\(.applicationName) \(\.$exercise)",
        "Switch to \(\.$exercise) in \(.applicationName)",
      ],
      shortTitle: "Exercise",
      systemImageName: "dumbbell")
    AppShortcut(
      intent: StartSetIntent(),
      phrases: [
        "\(.applicationName) start set",
        "\(.applicationName) start the set",
      ],
      shortTitle: "Start set",
      systemImageName: "play.circle")
    AppShortcut(
      intent: EndSetIntent(),
      phrases: [
        "\(.applicationName) end set",
        "\(.applicationName) set done",
      ],
      shortTitle: "End set",
      systemImageName: "checkmark.circle")
    AppShortcut(
      intent: SetWeightIntent(),
      phrases: [
        "\(.applicationName) weight",
        "Change weight in \(.applicationName)",
      ],
      shortTitle: "Change weight",
      systemImageName: "scalemass")
    AppShortcut(
      intent: EndWorkoutIntent(),
      phrases: [
        "\(.applicationName) I'm done",
        "\(.applicationName) end workout",
        "\(.applicationName) workout done",
      ],
      shortTitle: "End workout",
      systemImageName: "flag.checkered")
  }
}
