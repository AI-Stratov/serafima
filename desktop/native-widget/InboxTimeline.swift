import Foundation
import WidgetKit

struct InboxCard: Decodable {
    let title: String
    let source: String
    let urgent: Bool
    var summary: String?
    var createdAt: String?
    var startsAt: String?
    var group: Group?

    struct Group: Decodable {
        let reason: String
        let count: Int
    }

    enum CodingKeys: String, CodingKey {
        case title, source, urgent, summary, group
        case createdAt = "created_at"
        case startsAt = "starts_at"
    }

    private static let sourceNames: [String: String] = {
        guard let url = Bundle.main.url(forResource: "sourceLabels", withExtension: "json"),
              let data = try? Data(contentsOf: url),
              let names = try? JSONDecoder().decode([String: String].self, from: data) else { return [:] }
        return names
    }()

    var sourceName: String { Self.sourceNames[source] ?? source }

    var overviewTitle: String {
        guard let group else { return title }
        return group.reason.prefix(1).uppercased() + group.reason.dropFirst()
    }

    func timeLabel(at now: Date) -> String? {
        if let start = Self.date(startsAt) {
            return start.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute(.twoDigits))
        }
        guard let created = Self.date(createdAt) else { return nil }
        let minutes = max(0, Int((now.timeIntervalSince(created) / 60).rounded()))
        if minutes == 0 { return "сейчас" }
        if minutes < 60 { return "\(minutes) мин" }
        let hours = Int((Double(minutes) / 60).rounded())
        if hours < 48 { return "\(hours) ч" }
        return "\(Int((Double(hours) / 24).rounded())) дн."
    }

    func overviewLabel(at now: Date) -> String? {
        guard let group else { return timeLabel(at: now) }
        return source == "jira"
            ? counted(group.count, one: "задача", few: "задачи", many: "задач")
            : cardCount(group.count)
    }

    private static func date(_ text: String?) -> Date? {
        guard let text else { return nil }
        return (try? Date.ISO8601FormatStyle(includingFractionalSeconds: true).parse(text))
            ?? (try? Date.ISO8601FormatStyle().parse(text))
    }
}

private func counted(_ count: Int, one: String, few: String, many: String) -> String {
    let unit: String
    switch (count % 100, count % 10) {
    case (11...14, _): unit = many
    case (_, 1): unit = one
    case (_, 2...4): unit = few
    default: unit = many
    }
    return "\(count) \(unit)"
}

func cardCount(_ count: Int) -> String {
    counted(count, one: "карточка", few: "карточки", many: "карточек")
}

enum InboxPresence: String, Decodable {
    case attention, working, degraded, idle
}

struct InboxSnapshot: Decodable {
    enum Status: String, Decodable {
        case ready, offline
    }

    let version: Int
    let updatedAtMs: Int64
    let status: Status
    let totalOpen: Int
    let cards: [InboxCard]
    var presence: InboxPresence?

    enum CodingKeys: String, CodingKey {
        case version, status, cards, presence
        case updatedAtMs = "updated_at_ms"
        case totalOpen = "total_open"
    }

    static let freshness: TimeInterval = 30 * 60

    var updatedAt: Date { Date(timeIntervalSince1970: Double(updatedAtMs) / 1_000) }
    var expiresAt: Date { updatedAt.addingTimeInterval(Self.freshness) }

    static func read() -> InboxSnapshot? {
        let domain = WidgetContract.preferencesDomain as CFString
        guard let data = CFPreferencesCopyAppValue(WidgetContract.snapshotKey as CFString, domain) as? Data,
              let snapshot = try? JSONDecoder().decode(Self.self, from: data),
              snapshot.version == 1, snapshot.updatedAtMs > 0, snapshot.totalOpen >= 0 else { return nil }
        return snapshot
    }
}

enum InboxContent {
    case waiting
    case offline
    case stale(Date)
    case inbox([InboxCard], total: Int, presence: InboxPresence)
}

struct InboxEntry: TimelineEntry {
    let date: Date
    let content: InboxContent
    let appearance: InboxAppearance

    init(date: Date, snapshot: InboxSnapshot?, appearance: InboxAppearance = .standard) {
        self.date = date
        self.appearance = appearance
        guard let snapshot else { content = .waiting; return }
        if date >= snapshot.expiresAt {
            content = .stale(snapshot.updatedAt)
        } else if snapshot.status == .offline {
            content = .offline
        } else {
            let total = max(snapshot.totalOpen, snapshot.cards.count)
            let presence = snapshot.presence ?? (total > 0 ? .attention : .idle)
            content = .inbox(Array(snapshot.cards.prefix(3)), total: total, presence: presence)
        }
    }

    static func preview(at date: Date, appearance: InboxAppearance = .standard) -> Self {
        let meeting = Calendar.current.date(bySettingHour: 14, minute: 30, second: 0, of: date)
        let cards = [
            InboxCard(title: "Ревью вебхуков Stripe", source: "gitlab", urgent: false,
                      summary: "Дмитрий ждёт до 17:00.", createdAt: date.addingTimeInterval(-26 * 3600).ISO8601Format()),
            InboxCard(title: "Лимиты Stripe", source: "jira", urgent: false, group: .init(reason: "Задачи без движения", count: 2)),
            InboxCard(title: "Синк по релизу Q4", source: "calendar", urgent: false, startsAt: meeting?.ISO8601Format())
        ]
        let preview = InboxSnapshot(version: 1, updatedAtMs: Int64(date.timeIntervalSince1970 * 1_000),
                                    status: .ready, totalOpen: cards.count, cards: cards)
        return Self(date: date, snapshot: preview, appearance: appearance)
    }
}

struct InboxProvider: TimelineProvider {
    private static let refreshLead: TimeInterval = 5 * 60
    private static let ageUpdateInterval: TimeInterval = 5 * 60

    func placeholder(in context: Context) -> InboxEntry { .preview(at: .now, appearance: .read()) }

    func getSnapshot(in context: Context, completion: @escaping @Sendable (InboxEntry) -> Void) {
        let now = Date.now
        let appearance = InboxAppearance.read()
        completion(context.isPreview ? .preview(at: now, appearance: appearance)
                                    : InboxEntry(date: now, snapshot: .read(), appearance: appearance))
    }

    func getTimeline(in context: Context, completion: @escaping @Sendable (Timeline<InboxEntry>) -> Void) {
        let now = Date.now
        let snapshot = InboxSnapshot.read()
        let appearance = InboxAppearance.read()
        var entries = [InboxEntry(date: now, snapshot: snapshot, appearance: appearance)]
        var refresh = now.addingTimeInterval(InboxSnapshot.freshness)
        if let snapshot, snapshot.expiresAt > now {
            if snapshot.status == .ready && snapshot.cards.contains(where: { $0.createdAt != nil }) {
                var next = now.addingTimeInterval(Self.ageUpdateInterval)
                while next < snapshot.expiresAt {
                    entries.append(InboxEntry(date: next, snapshot: snapshot, appearance: appearance))
                    next = next.addingTimeInterval(Self.ageUpdateInterval)
                }
            }
            entries.append(InboxEntry(date: snapshot.expiresAt, snapshot: snapshot, appearance: appearance))
            refresh = max(now.addingTimeInterval(Self.refreshLead), snapshot.expiresAt.addingTimeInterval(-Self.refreshLead))
        }
        completion(Timeline(entries: entries, policy: .after(refresh)))
    }
}
