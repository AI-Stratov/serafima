import AppKit
import Darwin

struct InstallFailure: LocalizedError {
    var errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

func exchange(_ first: URL, _ second: URL) throws {
    guard renamex_np(first.path, second.path, UInt32(RENAME_SWAP)) == 0 else {
        throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
}

func launch(_ url: URL) async throws {
    let configuration = NSWorkspace.OpenConfiguration()
    configuration.activates = false
    _ = try await NSWorkspace.shared.openApplication(at: url, configuration: configuration)
}

func processIsRunning(_ app: NSRunningApplication) -> Bool {
    let pid = app.processIdentifier
    // A command-line installer may retain a stale isTerminated value from Launch Services.
    return pid > 0 && (Darwin.kill(pid, 0) == 0 || errno == EPERM)
}

func replace(_ source: URL, _ target: URL, install: Bool) async throws {
    let files = FileManager.default
    guard let id = Bundle(url: source)?.bundleIdentifier else {
        throw InstallFailure("У сборки отсутствует идентификатор приложения.")
    }
    guard (try? files.destinationOfSymbolicLink(atPath: target.path)) == nil else {
        throw InstallFailure("Укажите папку приложения вместо символьной ссылки.")
    }
    guard files.fileExists(atPath: target.path) else {
        try files.moveItem(at: source, to: target)
        return
    }
    guard Bundle(url: target)?.bundleIdentifier == id else {
        throw InstallFailure("В выбранной папке уже находится другое приложение.")
    }
    let running = NSRunningApplication.runningApplications(withBundleIdentifier: id).filter {
        $0.bundleURL?.resolvingSymlinksInPath().path == target.resolvingSymlinksInPath().path
    }
    if !running.isEmpty {
        guard install else { throw InstallFailure("Сборка по выбранному пути сейчас запущена.") }
        for app in running where processIsRunning(app) {
            guard app.terminate() || !processIsRunning(app) else {
                throw InstallFailure("Не удалось закрыть приложение для обновления.")
            }
        }
        let deadline = ProcessInfo.processInfo.systemUptime + 10
        while running.contains(where: processIsRunning) {
            guard ProcessInfo.processInfo.systemUptime < deadline else {
                throw InstallFailure("Приложение ещё работает. Обновление остановлено.")
            }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
    }
    do {
        try exchange(source, target)
    } catch {
        if !running.isEmpty { try await launch(target) }
        throw error
    }
    guard !running.isEmpty else { return }
    do {
        try await launch(target)
    } catch let launchError {
        try exchange(source, target)
        try await launch(target)
        throw launchError
    }
}

do {
    let args = CommandLine.arguments
    guard args.count == 4 && ["build", "install"].contains(args[3]) else {
        throw InstallFailure("Нужны исходная сборка, путь назначения и режим сборки или установки.")
    }
    try await replace(URL(fileURLWithPath: args[1]), URL(fileURLWithPath: args[2]), install: args[3] == "install")
} catch {
    FileHandle.standardError.write(Data("\(error.localizedDescription)\n".utf8))
    exit(EXIT_FAILURE)
}
