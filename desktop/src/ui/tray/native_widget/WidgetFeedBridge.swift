import Foundation
import WidgetKit

@_cdecl("serafima_widget_publish")
public func publishWidgetFeed(_ bytes: UnsafePointer<UInt8>, _ count: Int, _ reload: UInt8) -> Int32 {
    storeWidgetValue(bytes, count, key: WidgetContract.snapshotKey, reload: reload != 0)
}

@_cdecl("serafima_widget_set_appearance")
public func setWidgetAppearance(_ bytes: UnsafePointer<UInt8>, _ count: Int) -> Int32 {
    storeWidgetValue(bytes, count, key: WidgetContract.appearanceKey, reload: true)
}

private func storeWidgetValue(_ bytes: UnsafePointer<UInt8>, _ count: Int, key: String, reload: Bool) -> Int32 {
    guard Bundle.main.bundleIdentifier == WidgetContract.appIdentifier else { return 0 }
    let domain = WidgetContract.preferencesDomain as CFString
    let data = Data(bytes: bytes, count: count)
    if key == WidgetContract.appearanceKey,
       let previous = CFPreferencesCopyAppValue(key as CFString, domain) as? Data, previous == data,
       CFPreferencesAppSynchronize(domain) { return 0 }
    CFPreferencesSetAppValue(key as CFString, data as CFData, domain)
    guard CFPreferencesAppSynchronize(domain) else { return -1 }
    if reload {
        WidgetCenter.shared.reloadTimelines(ofKind: WidgetContract.kind)
    }
    return 0
}
