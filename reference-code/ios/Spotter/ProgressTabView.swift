import Charts
import ComposableArchitecture
import SwiftUI

/// The Progress tab (specs 2026-12-18 §1, 2026-12-20): Calendar, Exercises or Muscles.
struct ProgressTabView: View {
  let store: StoreOf<ProgressFeature>

  var body: some View {
    NavigationStack {
      VStack(spacing: 0) {
        Picker("Show", selection: Binding(get: { store.part }, set: { store.send(.partChosen($0)) })) {
          Text("Calendar").tag(ProgressFeature.Part.calendar)
          Text("Exercises").tag(ProgressFeature.Part.exercises)
          Text("Muscles").tag(ProgressFeature.Part.muscles)
        }
        .pickerStyle(.segmented)
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        if let failure = store.failure, store.opened == nil {
          Text(failure).scaledFont(15, .semibold).foregroundStyle(Theme.dangerText).padding(8)
        }
        switch store.part {
        case .calendar: CalendarView(store: store)
        case .exercises: ProgressExercisesView(store: store)
        case .muscles: MusclesView(store: store)
        }
      }
      .background(Theme.bg)
      .navigationTitle("Progress")
      .onAppear { store.send(.appeared) }
      .navigationDestination(isPresented: Binding(get: { store.workout.opened != nil },
                                                  set: { if !$0 { store.send(.workout(.detailClosed)) } })) {
        SessionDetailView(store: store.scope(state: \.workout, action: \.workout))
      }
      .navigationDestination(isPresented: Binding(get: { store.opened != nil },
                                                  set: { if !$0 { store.send(.exerciseClosed) } })) {
        ExerciseProgressView(store: store)
      }
    }
  }
}

/// The months, newest first, the days trained filled.
private struct CalendarView: View {
  let store: StoreOf<ProgressFeature>

  var body: some View {
    if let days = store.days {
      ScrollView {
        LazyVStack(spacing: 24) {
          ForEach(ProgressDisplay.months(days)) { month in
            MonthView(month: month) { store.send(.dayTapped($0)) }
          }
        }
        .padding(16)
      }
      .refreshable { await store.send(.appeared).finish() }
      .confirmationDialog(
        "Which workout?",
        isPresented: Binding(get: { !store.choosingDay.isEmpty }, set: { if !$0 { store.send(.dayChoiceCancelled) } }),
        titleVisibility: .visible
      ) {
        ForEach(store.choosingDay, id: \.sessionId) { workout in
          Button(ProgressDisplay.choice(workout)) { store.send(.workoutChosen(workout.sessionId)) }
        }
      }
    } else {
      Waiting(failed: store.failure != nil)
    }
  }
}

private struct MonthView: View {
  let month: ProgressDisplay.Month
  let tapped: ([TrainingDay]) -> Void

  private let columns = Array(repeating: GridItem(.flexible(), spacing: 4), count: 7)

  var body: some View {
    VStack(spacing: 8) {
      HStack(alignment: .firstTextBaseline) {
        Text(month.title).scaledFont(17, .bold).foregroundStyle(Theme.text)
        Spacer()
        Text(month.count).scaledFont(14).foregroundStyle(Theme.dim)
      }
      .accessibilityElement(children: .combine)
      .accessibilityAddTraits(.isHeader)
      LazyVGrid(columns: columns, spacing: 4) {
        ForEach(Array(ProgressDisplay.weekdays().enumerated()), id: \.offset) { _, name in
          Text(name).scaledFont(12, .semibold).foregroundStyle(Theme.dim).accessibilityHidden(true)
        }
        ForEach(Array(month.cells.enumerated()), id: \.offset) { _, day in
          if let day { DayView(day: day, tapped: tapped) } else { Color.clear.frame(height: 40) }
        }
      }
    }
  }
}

private struct DayView: View {
  let day: ProgressDisplay.Day
  let tapped: ([TrainingDay]) -> Void

  var body: some View {
    if day.workouts.isEmpty {
      number.foregroundStyle(day.today ? Theme.text : Theme.dim).accessibilityHidden(true)
    } else {
      Button { tapped(day.workouts) } label: {
        number.foregroundStyle(Theme.onAccent).background(Circle().fill(Theme.accent).frame(width: 36, height: 36))
      }
      .buttonStyle(.plain)
      .accessibilityLabel("\(day.name), \(Plural.count(day.workouts.count, "workout", "workouts"))")
    }
  }

  private var number: some View {
    Text("\(day.number)")
      .font(.system(size: 15, weight: day.workouts.isEmpty ? .regular : .bold))
      .monospacedDigit()
      .frame(maxWidth: .infinity, minHeight: 40)
      .overlay { if day.today { Circle().stroke(Theme.text, lineWidth: 1.5).frame(width: 38, height: 38) } }
      .contentShape(Rectangle())
  }
}

private struct ProgressExercisesView: View {
  let store: StoreOf<ProgressFeature>

  var body: some View {
    if let exercises = store.exercises {
      List(exercises, id: \.slug) { exercise in
        Button { store.send(.exerciseTapped(exercise)) } label: {
          HStack {
            VStack(alignment: .leading, spacing: 2) {
              Text(ProgressDisplay.name(exercise.slug, exercise.name)).scaledFont(17, .bold)
                .foregroundStyle(Theme.text)
              Text(ProgressDisplay.subtitle(exercise)).scaledFont(14).foregroundStyle(Theme.dim)
            }
            Spacer()
            Image(systemName: "chevron.right").font(.footnote.bold()).foregroundStyle(Theme.dim)
              .accessibilityHidden(true)
          }
        }
        .listRowBackground(Theme.panel)
      }
      .scrollContentBackground(.hidden)
      .refreshable { await store.send(.appeared).finish() }
    } else {
      Waiting(failed: store.failure != nil)
    }
  }
}

/// One exercise: its records, whose tiles choose the chart, the chart, and the span.
private struct ExerciseProgressView: View {
  let store: StoreOf<ProgressFeature>

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 20) {
        if let failure = store.failure {
          Text(failure).scaledFont(15, .semibold).foregroundStyle(Theme.dangerText)
        }
        if let progress = store.progress {
          if let metric = store.shownMetric {
            SectionLabel(text: "Records")
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible())], spacing: 10) {
              ForEach(ProgressDisplay.tiles(progress)) { tile in
                RecordTile(tile: tile, chosen: tile.id == metric) { store.send(.metricTapped(tile.id)) }
              }
            }
            Picker("Span", selection: Binding(get: { store.span }, set: { store.send(.spanChosen($0)) })) {
              ForEach(ProgressFeature.Span.allCases, id: \.self) { Text(ProgressDisplay.name($0)).tag($0) }
            }
            .pickerStyle(.segmented)
            ProgressChart(title: ProgressDisplay.title(metric, category: progress.category), metric: metric,
                          category: progress.category, dots: ProgressDisplay.dots(progress, metric, store.span))
              .id("\(metric.rawValue) \(store.span)")  // a new chart: nothing stays selected
          } else {
            Text("No numbers yet").scaledFont(15).foregroundStyle(Theme.dim)
          }
          if let worked = ProgressDisplay.worked(progress) {
            VStack(alignment: .leading, spacing: 8) {
              SectionLabel(text: "Muscles")
              Text(worked).scaledFont(16).foregroundStyle(Theme.text)
            }
          }
          if !progress.cues.isEmpty { Steps(title: "Your cues", steps: progress.cues) }
          if !progress.guide.isEmpty { Steps(title: "How to", steps: progress.guide) }
        } else if store.failure == nil {
          ProgressView().frame(maxWidth: .infinity)
        }
      }
      .padding(16)
    }
    .background(Theme.bg)
    .navigationTitle(store.opened.map { ProgressDisplay.name($0.slug, $0.name) } ?? "")
    .navigationBarTitleDisplayMode(.inline)
    .refreshable { await store.send(.exerciseAppeared).finish() }
    .onAppear { store.send(.exerciseAppeared) }
  }
}

/// Numbered sentences under a heading.
private struct Steps: View {
  let title: String
  let steps: [String]

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      SectionLabel(text: title)
      ForEach(Array(steps.enumerated()), id: \.offset) { index, step in
        HStack(alignment: .firstTextBaseline, spacing: 10) {
          Text("\(index + 1)").scaledFont(16, .bold).monospacedDigit().foregroundStyle(Theme.dim)
          Text(step).scaledFont(16).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
      }
    }
  }
}

/// A week's sets by muscle: a bar each, with a mark at the usual week.
private struct MusclesView: View {
  let store: StoreOf<ProgressFeature>

  var body: some View {
    if let sets = store.muscles {
      let week = ProgressDisplay.week(sets, back: store.weeksBack)
      ScrollView {
        VStack(alignment: .leading, spacing: 16) {
          HStack {
            arrow("chevron.left", "Week before", store.weeksBack + 1, enabled: week.hasEarlier)
            Text(week.title).scaledFont(17, .bold).foregroundStyle(Theme.text).frame(maxWidth: .infinity)
              .accessibilityAddTraits(.isHeader)
            arrow("chevron.right", "Week after", store.weeksBack - 1, enabled: store.weeksBack > 0)
          }
          if week.rows.isEmpty {
            Text("No sets yet").scaledFont(15).foregroundStyle(Theme.dim).frame(maxWidth: .infinity, minHeight: 120)
          } else {
            VStack(spacing: 0) {
              ForEach(week.rows) { row in
                MuscleRowView(row: row, most: week.most, open: store.openMuscle == row.id) {
                  store.send(.muscleTapped(row.id))
                }
              }
            }
            .padding(.vertical, 6)
            .background(Theme.panel, in: RoundedRectangle(cornerRadius: 12))
            Text("Sets in the week. One counts 1 for a main muscle and ½ for a muscle that helps. Lighter warm-up sets "
              + "aren't counted. The white mark is your usual week: the average of the \(ProgressDisplay.usualWeeks) before.")
              .scaledFont(13).foregroundStyle(Theme.dim)
          }
        }
        .padding(16)
      }
      .refreshable { await store.send(.appeared).finish() }
    } else {
      Waiting(failed: store.failure != nil)
    }
  }

  private func arrow(_ image: String, _ label: String, _ back: Int, enabled: Bool) -> some View {
    Button { store.send(.weekChosen(back)) } label: {
      Image(systemName: image).font(.body.bold()).frame(width: 44, height: 44).contentShape(Rectangle())
    }
    .foregroundStyle(enabled ? Theme.accent : Theme.line)
    .disabled(!enabled)
    .accessibilityLabel(label)
  }
}

private struct MuscleRowView: View {
  let row: ProgressDisplay.MuscleRow
  let most: Double
  let open: Bool
  let tapped: () -> Void

  var body: some View {
    Button(action: tapped) {
      VStack(alignment: .leading, spacing: 6) {
        HStack(alignment: .firstTextBaseline) {
          Text(row.name).scaledFont(15, .semibold).foregroundStyle(Theme.text)
          Spacer()
          Text(ProgressDisplay.sets(row)).scaledFont(14).monospacedDigit().foregroundStyle(Theme.dim)
        }
        bar
        if open {
          Text(row.exercises.isEmpty ? "No sets this week" : row.exercises.joined(separator: " · "))
            .scaledFont(14).foregroundStyle(Theme.dim).multilineTextAlignment(.leading)
        }
      }
      .padding(.horizontal, 12)
      .padding(.vertical, 8)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .accessibilityElement(children: .ignore)
    .accessibilityLabel("\(row.name), \(ProgressDisplay.sets(row)) sets")
    .accessibilityValue(open ? row.exercises.joined(separator: ", ") : "")
    .accessibilityHint("Lists the exercises")
    .accessibilityAddTraits(.isButton)
  }

  private var bar: some View {
    GeometryReader { space in
      ZStack(alignment: .leading) {
        Capsule().fill(Theme.line).frame(height: 8)
        if row.sets > 0 {
          Capsule().fill(Theme.accent).frame(width: max(8, space.size.width * row.sets / most), height: 8)
        }
        if let usual = row.usual {
          RoundedRectangle(cornerRadius: 1).fill(Theme.text).frame(width: 3, height: 16)
            .overlay(RoundedRectangle(cornerRadius: 1).stroke(Theme.panel, lineWidth: 1))
            .offset(x: min(space.size.width - 3, space.size.width * usual / most))
        }
      }
      .frame(maxHeight: .infinity)
    }
    .frame(height: 16)
  }
}

private struct RecordTile: View {
  let tile: ProgressDisplay.Tile
  let chosen: Bool
  let tapped: () -> Void

  var body: some View {
    Button(action: tapped) {
      VStack(alignment: .leading, spacing: 4) {
        Text(tile.title).scaledFont(13, .semibold).foregroundStyle(Theme.dim)
        Text(tile.value).scaledFont(24, .bold).foregroundStyle(Theme.text)
        Text(tile.detail).scaledFont(12).foregroundStyle(Theme.dim).multilineTextAlignment(.leading)
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
      .padding(12)
      .background(Theme.panel, in: RoundedRectangle(cornerRadius: 12))
      .overlay(RoundedRectangle(cornerRadius: 12).stroke(chosen ? Theme.accent : Theme.line,
                                                         lineWidth: chosen ? 2 : 1))
    }
    .buttonStyle(.plain)
    .accessibilityAddTraits(chosen ? .isSelected : [])
    .accessibilityHint("Shows it on the chart")
  }
}

/// One line, a dot a workout. A finger on it reads the nearest workout; else the header has the latest.
private struct ProgressChart: View {
  let title: String
  let metric: ProgressMetric
  let category: String
  let dots: [ProgressDisplay.Dot]

  @State private var finger: Date?

  private var shown: ProgressDisplay.Dot? {
    finger.flatMap { ProgressDisplay.nearest(dots, to: $0) } ?? dots.last
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      VStack(alignment: .leading, spacing: 2) {
        Text(title).scaledFont(15, .semibold).foregroundStyle(Theme.text)
        if let shown {
          Text("\(ProgressDisplay.value(shown.value, metric, category: category)) · \(day(shown.at))")
            .scaledFont(14).foregroundStyle(Theme.dim)
        }
      }
      if dots.isEmpty {
        Text("No workouts with this in the chosen time").scaledFont(15).foregroundStyle(Theme.dim)
          .frame(maxWidth: .infinity, minHeight: 240)
      } else {
        chart
      }
    }
    .padding(12)
    .background(Theme.panel, in: RoundedRectangle(cornerRadius: 12))
  }

  private var chart: some View {
    Chart {
      ForEach(dots) { dot in
        LineMark(x: .value("Day", dot.at), y: .value(title, dot.value), series: .value("Run", dot.run))
          .lineStyle(StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round))
          .foregroundStyle(Theme.accent)
        if dots.count <= 40 || dot.alone {  // more would only thicken the line
          PointMark(x: .value("Day", dot.at), y: .value(title, dot.value)).symbolSize(40)
            .foregroundStyle(Theme.accent)
        }
      }
      if finger != nil, let shown {
        RuleMark(x: .value("Day", shown.at)).lineStyle(StrokeStyle(lineWidth: 1)).foregroundStyle(Theme.dim)
        PointMark(x: .value("Day", shown.at), y: .value(title, shown.value)).symbolSize(110)
          .foregroundStyle(Theme.text)
      }
    }
    .chartXSelection(value: $finger)
    .chartYScale(domain: .automatic(includesZero: false))
    .chartXScale(range: .plotDimension(startPadding: 6, endPadding: 44))  // room for the last day's label
    .chartYAxis {
      AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) { _ in
        AxisGridLine().foregroundStyle(Theme.line)
        AxisValueLabel().foregroundStyle(Theme.dim)
      }
    }
    .chartXAxis {
      AxisMarks(values: .automatic(desiredCount: 4)) { _ in
        AxisValueLabel(format: years ? .dateTime.month(.abbreviated).year(.twoDigits) : .dateTime.day().month(.abbreviated))
          .foregroundStyle(Theme.dim)
      }
    }
    .frame(height: 240)
  }

  /// The dots cover more than about four months: the axis names months, not days.
  private var years: Bool {
    guard let first = dots.first, let last = dots.last else { return false }
    return last.at.timeIntervalSince(first.at) > 120 * 86_400
  }

  private func day(_ date: Date) -> String {
    date.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated).year())
  }
}

private struct Waiting: View {
  let failed: Bool

  var body: some View {
    Group { if failed { Color.clear } else { ProgressView() } }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
  }
}
