import SwiftUI
import WidgetKit

@main
struct InboxWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: WidgetContract.kind, provider: InboxProvider()) { entry in
            SystemInboxEntry(entry: entry)
        }
        .configurationDisplayName("К разбору")
        .description("Карточки из подключённых сервисов. Нажмите, чтобы открыть панель.")
        .supportedFamilies([.systemSmall, .systemMedium])
        .contentMarginsDisabled()
    }
}

private struct SystemInboxEntry: View {
    @Environment(\.widgetFamily) private var family
    @Environment(\.widgetRenderingMode) private var renderingMode
    @Environment(\.colorScheme) private var systemScheme
    @Environment(\.colorSchemeContrast) private var contrast
    let entry: InboxEntry

    var body: some View {
        let fullColor = renderingMode == .fullColor
        let scheme = fullColor ? entry.appearance.scheme(for: systemScheme) : systemScheme
        let ink = WidgetInk(appearance: entry.appearance, scheme: scheme, usesPalette: fullColor && contrast != .increased)
        InboxWidgetView(entry: entry, family: family, ink: ink)
            .containerBackground(for: .widget) { InboxMaterial(ink: ink) }
            .environment(\.colorScheme, scheme)
            .widgetURL(URL(string: "serafima-tray://inbox"))
    }
}

struct InboxWidgetView: View {
    let entry: InboxEntry
    let family: WidgetFamily
    let ink: WidgetInk

    var body: some View {
        Group {
            switch entry.content {
            case let .inbox(cards, total, presence):
                if family == .systemMedium && !cards.isEmpty {
                    overview(cards, presence: presence)
                } else if presence == .attention, let card = cards.first {
                    square(card)
                } else {
                    presenceNotice(presence, total: total)
                }
            case .waiting:
                notice("tray", "Пока нет данных", "Откройте панель для обновления.")
            case .offline:
                notice("wifi.slash", "Нет связи", "Карточки появятся после подключения.")
            case let .stale(updated):
                let today = Calendar.current.isDate(updated, inSameDayAs: entry.date)
                let time = updated.formatted(date: today ? .omitted : .abbreviated, time: .shortened)
                notice("clock", "Данные устарели", "Обновлено " + time)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .foregroundStyle(ink.primary)
    }

    private func square(_ card: InboxCard) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 5) {
                SourceMark(source: card.source, ink: ink)
                Text(card.sourceName).font(.system(size: 11, weight: .semibold)).foregroundStyle(ink.secondary).lineLimit(1)
                Spacer(minLength: 2)
                if let label = card.timeLabel(at: entry.date) { age(label) }
            }
            Spacer(minLength: 5)
            headline(card.title)
            if let detail = card.summary, !detail.isEmpty {
                Text(detail).font(.system(size: 12)).foregroundStyle(ink.secondary).lineLimit(2).padding(.top, 5)
            }
        }
        .padding(15)
        .privacySensitive()
        .accessibilityElement(children: .combine)
        .accessibilityHint(card.urgent ? "Требует внимания" : "")
    }

    private func overview(_ cards: [InboxCard], presence: InboxPresence) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 6) {
                Text("Сейчас").font(.system(size: 14, weight: .semibold))
                Spacer(minLength: 2)
                age(presence == .attention ? cardCount(cards.count) : statusLabel(presence)).privacySensitive()
            }
            .padding(.horizontal, 4).padding(.bottom, 5)

            ForEach(cards.indices, id: \.self) { index in
                let card = cards[index]
                if index > 0 {
                    Rectangle().fill(ink.line).frame(height: 0.5).padding(.leading, 35).padding(.trailing, 5)
                }
                HStack(spacing: 8) {
                    SourceMark(source: card.source, ink: ink).frame(width: 21)
                    VStack(alignment: .leading, spacing: 2) {
                        if !card.sourceName.isEmpty {
                            Text(card.sourceName).font(.system(size: 10.5)).foregroundStyle(ink.meta).lineLimit(1)
                        }
                        Text(card.overviewTitle).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                    }
                    Spacer(minLength: 2)
                    if let label = card.overviewLabel(at: entry.date) { age(label) }
                }
                .padding(.horizontal, 6)
                .frame(maxWidth: .infinity, maxHeight: 43, alignment: .leading)
                .privacySensitive()
                .accessibilityElement(children: .combine)
                .accessibilityHint(card.urgent ? "Требует внимания" : "")
            }
            if cards.count < 3 { Spacer(minLength: 0) }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
    }

    private func age(_ label: String) -> some View {
        Text(label).font(.system(size: 10.5, weight: .medium)).monospacedDigit()
            .foregroundStyle(ink.meta).lineLimit(1).fixedSize(horizontal: true, vertical: false)
    }

    private func headline(_ title: String) -> some View {
        Text(title).font(.system(size: 18, weight: .semibold)).tracking(-0.35).lineLimit(3)
    }

    private func notice(_ symbol: String, _ title: String, _ detail: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Image(systemName: symbol).font(.system(size: 14, weight: .medium))
                .foregroundStyle(ink.secondary).accessibilityHidden(true)
            Spacer(minLength: 5)
            headline(title)
            Text(detail).font(.system(size: 12)).foregroundStyle(ink.secondary).lineLimit(2).padding(.top, 5)
        }
        .padding(15)
    }

    private func statusLabel(_ presence: InboxPresence) -> String {
        switch presence {
        case .idle: "Всё спокойно"
        case .working: "Готовлю ответ"
        case .degraded: "Задержка источника"
        case .attention: "Есть важное"
        }
    }

    @ViewBuilder private func presenceNotice(_ presence: InboxPresence, total: Int) -> some View {
        switch presence {
        case .idle:
            notice("moon", statusLabel(presence), total == 0 ? "Новых карточек пока нет." : "Карточки доступны в панели.")
        case .working:
            notice("text.bubble", statusLabel(presence), "Сверяю детали поручения.")
        case .degraded:
            notice("clock", statusLabel(presence), "Подробности в панели.")
        case .attention:
            notice("tray", cardCount(total), "Открыть панель")
        }
    }
}

private struct SourceMark: View {
    let source: String
    let ink: WidgetInk

    private static let templates: [String: NSImage] = {
        var result = [String: NSImage]()
        for name in ["gitlab", "jira", "calendar"] {
            if let url = Bundle.main.url(forResource: name, withExtension: "svg", subdirectory: "source-icons"),
               let image = NSImage(contentsOf: url) {
                result[name] = image
            }
        }
        return result
    }()

    var body: some View {
        let role = source == "caldav" ? "calendar" : source
        let image = Self.templates[role].map { Image(nsImage: $0) } ?? Image(systemName: fallback(for: role))
        image.renderingMode(.template).resizable().scaledToFit().frame(width: 15, height: 15)
            .foregroundStyle(ink.source(role)).widgetAccentable().accessibilityHidden(true)
    }

    private func fallback(for role: String) -> String {
        switch role {
        case "calendar": "calendar"
        case "gitlab": "chevron.left.forwardslash.chevron.right"
        case "jira": "checklist"
        case "mail": "envelope"
        case "telegram": "paperplane"
        case "sentry": "exclamationmark.triangle"
        case "confluence": "doc.text"
        default: "text.bubble"
        }
    }
}
