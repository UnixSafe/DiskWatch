import Foundation

/// Persistance sur disque. L'historique est un JSONL append-only : écrire un
/// relevé coûte une ligne, pas une réécriture du fichier entier.
final class Store {
    let dir: URL
    let configURL: URL
    let historyURL: URL
    let cleanupsURL: URL
    let foldersURL: URL
    let stateURL: URL

    private let pretty: JSONEncoder = {
        let e = JSONEncoder()
        e.outputFormatting = [.prettyPrinted, .sortedKeys]
        return e
    }()

    init() {
        dir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/DiskWatch", isDirectory: true)
        configURL  = dir.appendingPathComponent("config.json")
        historyURL = dir.appendingPathComponent("history.jsonl")
        cleanupsURL = dir.appendingPathComponent("cleanups.jsonl")
        foldersURL = dir.appendingPathComponent("folders.json")
        stateURL   = dir.appendingPathComponent("state.json")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    // MARK: Réglages

    func loadConfig() -> Config {
        guard let d = try? Data(contentsOf: configURL),
              let c = try? JSONDecoder().decode(Config.self, from: d) else {
            let fresh = Config()
            save(fresh)
            return fresh
        }
        return c
    }

    func save(_ c: Config) {
        if let d = try? pretty.encode(c) { try? d.write(to: configURL, options: .atomic) }
    }

    // MARK: Historique

    func append(_ s: Sample) { appendLine(s, to: historyURL) }

    func loadHistory() -> [Sample] { loadLines(Sample.self, from: historyURL) }

    @discardableResult
    func pruneHistory(retentionDays: Int) -> [Sample] {
        let cutoff = Date().timeIntervalSince1970 - Double(retentionDays) * 86400
        let kept = loadHistory().filter { $0.t >= cutoff }
        rewriteLines(kept, to: historyURL)
        return kept
    }

    // MARK: Nettoyages

    /// Un passage réel par ligne, sans le détail des éléments : le journal reste
    /// minuscule et ne conserve pas la liste de ce qui a été supprimé.
    func appendCleanup(_ r: CleanupRecord) { appendLine(r, to: cleanupsURL) }

    func loadCleanups() -> [CleanupRecord] { loadLines(CleanupRecord.self, from: cleanupsURL) }

    @discardableResult
    func pruneCleanups(retentionDays: Int) -> [CleanupRecord] {
        let cutoff = Date().timeIntervalSince1970 - Double(retentionDays) * 86400
        let kept = loadCleanups().filter { $0.t >= cutoff }
        // Fichier absent et rien à garder : inutile de le créer vide.
        if FileManager.default.fileExists(atPath: cleanupsURL.path) { rewriteLines(kept, to: cleanupsURL) }
        return kept
    }

    // MARK: JSONL

    private func appendLine<T: Encodable>(_ value: T, to url: URL) {
        guard var data = try? JSONEncoder().encode(value) else { return }
        data.append(0x0A)
        if let h = try? FileHandle(forWritingTo: url) {
            defer { try? h.close() }
            _ = try? h.seekToEnd()
            try? h.write(contentsOf: data)
        } else {
            try? data.write(to: url, options: .atomic)
        }
    }

    private func loadLines<T: Decodable>(_ type: T.Type, from url: URL) -> [T] {
        guard let d = try? Data(contentsOf: url),
              let text = String(data: d, encoding: .utf8) else { return [] }
        let dec = JSONDecoder()
        return text.split(separator: "\n").compactMap {
            guard let line = $0.data(using: .utf8) else { return nil }
            return try? dec.decode(T.self, from: line)
        }
    }

    private func rewriteLines<T: Encodable>(_ values: [T], to url: URL) {
        let enc = JSONEncoder()
        var out = Data()
        for v in values {
            if var line = try? enc.encode(v) { line.append(0x0A); out.append(line) }
        }
        try? out.write(to: url, options: .atomic)
    }

    // MARK: Dossiers et alertes

    func loadFolders() -> FolderStore {
        guard let d = try? Data(contentsOf: foldersURL),
              let f = try? JSONDecoder().decode(FolderStore.self, from: d) else { return FolderStore() }
        return f
    }

    func save(_ f: FolderStore) {
        if let d = try? pretty.encode(f) { try? d.write(to: foldersURL, options: .atomic) }
    }

    func loadState() -> AlertState {
        guard let d = try? Data(contentsOf: stateURL),
              let s = try? JSONDecoder().decode(AlertState.self, from: d) else { return AlertState() }
        return s
    }

    func save(_ s: AlertState) {
        if let d = try? pretty.encode(s) { try? d.write(to: stateURL, options: .atomic) }
    }
}
