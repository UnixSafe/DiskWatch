import Foundation

/// Nettoie les restes que laissent les outils de dev et les agents IA : caches
/// de compilation, dossiers temporaires de test, index de code orphelins, runs
/// Playwright anciens des worktrees et, sur demande, node_modules de projets
/// abandonnés.
///
/// Un seul principe : on ne supprime que ce qui se régénère seul et qu'aucun
/// processus n'utilise. Tout candidat passe deux garde-fous communs, établis
/// une fois par passage — rien d'ouvert (lsof), rien de modifié récemment.
/// Dans le doute, on garde : un disque un peu plein coûte moins cher qu'un
/// fichier de travail perdu.
///
/// Annulable, sur le modèle de `FolderScanner`. À appeler hors du thread
/// principal : un passage lit des centaines de milliers d'entrées. Une instance
/// sert pour un seul passage : une annulation demandée avant son démarrage ne
/// doit pas se perdre dans une remise à zéro.
final class Cleaner {
    /// En urgence, les caches se contentent de 3 h : Go rafraîchit la date d'une
    /// entrée au plus toutes les heures, donc 3 h laissent encore deux fois sa marge.
    static let urgentCacheAgeHours = 3

    /// En urgence, les runs Playwright ne sont gardés que 3 jours. Pas moins : le
    /// run d'une branche pas encore fusionnée sert de preuve de recette, et les
    /// passages d'urgence sont fréquents sur un disque qui se remplit.
    static let urgentRunAgeDays = 3

    private var cancelled = false
    private let lock = NSLock()

    var isCancelled: Bool {
        lock.lock(); defer { lock.unlock() }
        return cancelled
    }

    func cancel() {
        lock.lock(); cancelled = true; lock.unlock()
    }

    // MARK: Passage

    /// `progress` reçoit une fraction entre 0 et 1, sur une file de travail.
    /// Avec `dryRun`, le passage fait exactement le même chemin mais ne supprime rien.
    func run(config: Config, urgent: Bool, dryRun: Bool, auto: Bool = false,
             progress: ((Double) -> Void)? = nil) -> CleanupReport {
        let started = Date()
        let minAge = max(1, config.cleanupMinAgeHours)
        var report = CleanupReport(dryRun: dryRun, urgent: urgent, auto: auto,
                                   minAgeHours: minAge,
                                   cacheAgeHours: urgent ? min(minAge, Cleaner.urgentCacheAgeHours) : minAge)
        // Jamais sous l'âge minimal commun, même si celui-ci vaut 7 jours.
        let runDays = max(1, config.playwrightRunsMaxAgeDays)
        report.runAgeHours = max(minAge, 24 * (urgent ? min(runDays, Cleaner.urgentRunAgeDays) : runDays))
        report.freeBefore = Disk.stats()?.free

        func finish(_ status: CleanupStatus) -> CleanupReport {
            report.status = status
            report.items.sort { $0.bytes > $1.bytes }
            report.freeAfter = Disk.stats()?.free
            report.duration = Date().timeIntervalSince(started)
            progress?(1)
            return report
        }

        let rules = CleanupRule.allCases.filter { config.isEnabled($0) }
        guard !rules.isEmpty else { return finish(.completed) }

        progress?(0)
        // Sans la liste des fichiers ouverts, aucune suppression n'est sûre : on
        // s'arrête, y compris pour un aperçu, qui sinon promettrait de supprimer
        // ce qu'un vrai passage garderait.
        guard let open = Cleaner.openPaths(isCancelled: { self.isCancelled }) else {
            if isCancelled { return finish(.cancelled) }
            report.addError("lsof indisponible : impossible de savoir quels fichiers sont ouverts, rien n'est supprimé")
            return finish(.aborted)
        }

        let ctx = Context(now: started, dryRun: dryRun,
                          minAge: TimeInterval(minAge) * 3600,
                          cacheAge: TimeInterval(report.cacheAgeHours) * 3600,
                          runAge: TimeInterval(report.runAgeHours) * 3600,
                          openPaths: open)

        // La mesure ne pèse que 5 % de la barre ; le reste se partage entre les règles.
        let span = 0.95 / Double(rules.count)
        for (i, rule) in rules.enumerated() {
            if isCancelled { break }
            let base = 0.05 + span * Double(i)
            let step: (Double) -> Void = { progress?(base + span * min(max($0, 0), 1)) }
            switch rule {
            case .caches:      pruneCaches(config, ctx, &report, step)
            case .temp:        cleanTemp(config, ctx, &report, step)
            case .codeIndex:   cleanCodeIndex(ctx, &report, step)
            case .nodeModules: cleanNodeModules(config, ctx, &report, step)
            case .playwrightRuns: cleanPlaywrightRuns(config, ctx, &report, step)
            }
        }
        return finish(isCancelled ? .cancelled : .completed)
    }

    // MARK: Contexte d'un passage

    private struct Context {
        let now: Date
        let dryRun: Bool
        let minAge: TimeInterval
        let cacheAge: TimeInterval
        let runAge: TimeInterval
        let openPaths: Set<String>

        /// Vrai si un processus de l'utilisateur utilise ce chemin, ou quelque
        /// chose qu'il contient. On teste aussi la forme résolue : lsof rapporte
        /// toujours le chemin réel, jamais celui d'un lien symbolique.
        func isOpen(_ path: String) -> Bool {
            if openPaths.contains(Cleaner.normalized(path)) { return true }
            let real = URL(fileURLWithPath: path).resolvingSymlinksInPath().path
            return real != path && openPaths.contains(Cleaner.normalized(real))
        }
    }

    // MARK: Fichiers ouverts

    /// lsof rend les chemins réels (`/private/var/…`, `/private/tmp/…`) alors que
    /// `NSTemporaryDirectory()` et les scripts donnent `/var/…` et `/tmp/…`.
    /// On ramène tout à la même forme avant de comparer.
    static func normalized(_ path: String) -> String {
        var p = path
        if p.count > 1, p.hasSuffix("/") { p.removeLast() }
        if p == "/private/var" { return "/var" }
        if p.hasPrefix("/private/var/") { return "/var/" + p.dropFirst("/private/var/".count) }
        if p == "/tmp" { return "/private/tmp" }
        if p.hasPrefix("/tmp/") { return "/private/tmp/" + p.dropFirst("/tmp/".count) }
        return p
    }

    /// Tous les chemins ouverts par les processus de l'utilisateur, plus leurs
    /// dossiers ancêtres : un dossier dont un fichier est ouvert est lui-même en
    /// usage, et on ne peut pas le supprimer en entier. `nil` si lsof échoue.
    private static func openPaths(isCancelled: @escaping () -> Bool) -> Set<String>? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
        p.arguments = ["-nP", "-u", String(getuid()), "-Fn"]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return nil }

        // lsof peut rester bloqué sur un montage réseau figé. Un chien de garde
        // l'arrête à la demande d'annulation ou après deux minutes, et une sortie
        // tronquée vaut échec : une liste incomplète ne protège de rien.
        let stopped = StopFlag()
        let started = Date()
        let watchdog = DispatchSource.makeTimerSource(queue: .global(qos: .utility))
        watchdog.schedule(deadline: .now() + 0.5, repeating: 0.5)
        watchdog.setEventHandler {
            if isCancelled() || Date().timeIntervalSince(started) > 120 {
                stopped.set()
                p.terminate()
            }
        }
        watchdog.resume()

        // Lire avant d'attendre : un tube plein bloquerait le processus fils.
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        watchdog.cancel()
        guard !stopped.isSet, !data.isEmpty else { return nil }

        var set = Set<String>()
        for line in String(decoding: data, as: UTF8.self).split(separator: "\n") where line.first == "n" {
            let raw = line.dropFirst()
            // Les sockets et tubes n'ont pas de chemin : seuls les fichiers nous intéressent.
            guard raw.first == "/" else { continue }
            var path = normalized(String(raw))
            if !set.insert(path).inserted { continue }
            // Un ancêtre déjà présent a déjà ajouté les siens : on s'arrête là.
            while let slash = path.lastIndex(of: "/"), slash != path.startIndex {
                path = String(path[..<slash])
                if !set.insert(path).inserted { break }
            }
        }
        return set
    }

    private final class StopFlag {
        private let lock = NSLock()
        private var value = false
        var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
        func set() { lock.lock(); value = true; lock.unlock() }
    }

    // MARK: Inspection

    private static let keys: [URLResourceKey] = [
        .contentModificationDateKey, .totalFileAllocatedSizeKey, .fileAllocatedSizeKey,
        .isRegularFileKey, .isDirectoryKey, .isSymbolicLinkKey,
    ]
    private static let keySet = Set(keys)

    private static func allocated(_ v: URLResourceValues) -> Int64 {
        Int64(v.totalFileAllocatedSize ?? v.fileAllocatedSize ?? 0)
    }

    private static func exists(_ path: String) -> Bool {
        var st = stat()
        return lstat(path, &st) == 0
    }

    private enum Inspection {
        case idle(bytes: Int64)
        case active
        case gone
        case cancelled
    }

    /// Mesure une entrée et vérifie en même temps qu'elle est restée immobile
    /// depuis `cutoff` : un seul parcours, qui s'arrête dès qu'un fichier récent
    /// apparaît. Pour un fichier, seule sa propre date compte. Un lien symbolique
    /// n'est jamais suivi : le supprimer ne touche pas à sa cible.
    private func inspect(_ url: URL, newerThan cutoff: Date) -> Inspection {
        guard let own = try? url.resourceValues(forKeys: Cleaner.keySet) else { return .gone }
        if let m = own.contentModificationDate, m > cutoff { return .active }
        if own.isRegularFile == true { return .idle(bytes: Cleaner.allocated(own)) }
        guard own.isDirectory == true, own.isSymbolicLink != true,
              let walker = FileManager.default.enumerator(
                at: url, includingPropertiesForKeys: Cleaner.keys, options: [],
                errorHandler: { _, _ in true }) else { return .idle(bytes: 0) }

        var bytes: Int64 = 0
        var visited = 0
        while let child = walker.nextObject() as? URL {
            visited += 1
            if visited & 0xFF == 0, isCancelled { return .cancelled }
            guard let v = try? child.resourceValues(forKeys: Cleaner.keySet) else { continue }
            if let m = v.contentModificationDate, m > cutoff { return .active }
            if v.isRegularFile == true { bytes += Cleaner.allocated(v) }
        }
        return .idle(bytes: bytes)
    }

    private enum Removal { case removed, gone, failed }

    /// Supprime une entrée entière. Une entrée déjà disparue n'est pas une erreur :
    /// son propriétaire, ou un autre passage, a fini le travail à notre place.
    private func remove(_ path: String, _ report: inout CleanupReport) -> Removal {
        do {
            try FileManager.default.removeItem(atPath: path)
            return .removed
        } catch {
            if !Cleaner.exists(path) { return .gone }
            report.addError("\(Paths.abbreviate(path)) : \(error.localizedDescription)")
            return .failed
        }
    }

    // MARK: Règle 1 — caches de compilation

    /// Supprime les fichiers d'un cache qui n'ont pas servi depuis l'âge minimal,
    /// un par un, sans jamais toucher au dossier lui-même.
    ///
    /// Pourquoi c'est sûr : Go rafraîchit la date de modification d'une entrée à
    /// chaque usage, au plus toutes les heures. Un fichier plus vieux que l'âge
    /// minimal n'a donc servi à aucun build récent, et un fichier absent n'est
    /// qu'un échec de cache, que Go recompile sans rien casser. Staticcheck
    /// réutilise la même mécanique.
    ///
    /// Les fichiers posés directement à la racine (README, trim.txt) sont les
    /// métadonnées du cache et pèsent quelques octets : on les laisse.
    private func pruneCaches(_ config: Config, _ ctx: Context, _ report: inout CleanupReport,
                             _ step: (Double) -> Void) {
        let cutoff = ctx.now.addingTimeInterval(-ctx.cacheAge)
        let fm = FileManager.default

        for (i, raw) in config.cleanupCachePaths.enumerated() {
            if isCancelled { return }
            step(Double(i) / Double(max(config.cleanupCachePaths.count, 1)))

            let expanded = (Paths.expand(raw) as NSString).standardizingPath
            guard Cleaner.isSafeCacheRoot(expanded) else {
                report.addError("Cache ignoré, trop large ou hors du dossier personnel : \(raw)")
                continue
            }
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: expanded, isDirectory: &isDir), isDir.boolValue else { continue }

            // Résolu une fois : si la racine est un lien (cache déporté sur un autre
            // disque), lsof rapportera les chemins réels, pas ceux du lien.
            let root = URL(fileURLWithPath: expanded).resolvingSymlinksInPath()
            guard let walker = fm.enumerator(at: root, includingPropertiesForKeys: Cleaner.keys,
                                             options: [], errorHandler: { _, _ in true }) else { continue }
            var bytes: Int64 = 0
            var removed = 0
            var open = 0
            var visited = 0

            while let url = walker.nextObject() as? URL {
                visited += 1
                if visited & 0x3FF == 0, isCancelled { return }
                if walker.level < 2 { continue }
                guard let v = try? url.resourceValues(forKeys: Cleaner.keySet),
                      v.isRegularFile == true,
                      let modified = v.contentModificationDate, modified < cutoff else { continue }

                if ctx.openPaths.contains(Cleaner.normalized(url.path)) { open += 1; continue }

                let size = Cleaner.allocated(v)
                if ctx.dryRun { bytes += size; removed += 1; continue }
                if unlink(url.path) == 0 {
                    bytes += size; removed += 1
                } else if errno != ENOENT {
                    report.addError("\(Paths.abbreviate(url.path)) : \(String(cString: strerror(errno)))")
                }
            }
            if removed > 0 {
                report.add(CleanupItem(path: expanded, rule: .caches, bytes: bytes, count: removed))
            }
            if open > 0 {
                report.kept.append(CleanupKept(path: expanded, rule: .caches, reason: .open, count: open))
            }
        }
    }

    /// Une racine de cache trop large vaudrait un nettoyage de tout le dossier
    /// personnel : on exige un chemin franchement à l'intérieur, et jamais un
    /// dossier de premier niveau de ~/Library (~/Library/Caches en entier, par exemple).
    static func isSafeCacheRoot(_ expanded: String) -> Bool {
        let prefix = Paths.home + "/"
        guard expanded.hasPrefix(prefix) else { return false }
        let parts = expanded.dropFirst(prefix.count).split(separator: "/")
        if parts.count < 2 || parts.contains("..") { return false }
        return !(parts[0] == "Library" && parts.count < 3)
    }

    // MARK: Règle 2 — restes temporaires

    /// Un motif n'est accepté que s'il contient assez de lettres pour viser un
    /// nom précis : « * » ou « ?* » ne doivent pas vider le dossier temporaire.
    static func isValidPattern(_ pattern: String) -> Bool {
        !pattern.contains("/") && pattern.filter { !"*?[]".contains($0) }.count >= 3
    }

    /// `/private/tmp` et les dossiers temporaires de l'utilisateur. `NSTemporaryDirectory()`
    /// suit la variable TMPDIR, que le lanceur peut avoir détournée (terminal,
    /// bac à sable) : on ajoute le dossier que macOS attribue en propre à l'utilisateur.
    static func tempRoots() -> [String] {
        var candidates = ["/private/tmp"]
        var buffer = [CChar](repeating: 0, count: Int(PATH_MAX))
        if confstr(_CS_DARWIN_USER_TEMP_DIR, &buffer, buffer.count) > 0 {
            candidates.append(String(cString: buffer))
        }
        candidates.append(NSTemporaryDirectory())

        var seen = Set<String>()
        var roots: [String] = []
        for c in candidates {
            let path = c.count > 1 && c.hasSuffix("/") ? String(c.dropLast()) : c
            let key = normalized(path)
            // Garde-fou : une racine « / » ou le dossier personnel rendrait les motifs bien trop larges.
            guard key != "/", key != Paths.home, seen.insert(key).inserted else { continue }
            roots.append(path)
        }
        return roots
    }

    /// Les motifs s'appliquent aux entrées de premier niveau seulement. Une entrée
    /// est supprimée en entier, à condition de nous appartenir, de n'être ouverte
    /// par personne et de n'avoir pas bougé depuis l'âge minimal.
    private func cleanTemp(_ config: Config, _ ctx: Context, _ report: inout CleanupReport,
                           _ step: (Double) -> Void) {
        let fm = FileManager.default
        var patterns: [String] = []
        for p in config.cleanupTempPatterns.map({ $0.trimmingCharacters(in: .whitespaces) }) where !p.isEmpty {
            if Cleaner.isValidPattern(p) { patterns.append(p) }
            else { report.addError("Motif ignoré, trop large ou invalide : \(p)") }
        }

        var candidates: [String] = []
        for root in Cleaner.tempRoots() {
            guard let names = try? fm.contentsOfDirectory(atPath: root) else { continue }
            for name in names.sorted() where patterns.contains(where: { fnmatch($0, name, 0) == 0 }) {
                candidates.append(root + "/" + name)
            }
        }

        let cutoff = ctx.now.addingTimeInterval(-ctx.minAge)
        for (i, path) in candidates.enumerated() {
            if isCancelled { return }
            step(Double(i) / Double(candidates.count))

            // /private/tmp est partagé : ce qui n'est pas à nous n'est pas à nettoyer.
            guard let attrs = try? fm.attributesOfItem(atPath: path),
                  (attrs[.ownerAccountID] as? NSNumber)?.uint32Value == getuid() else { continue }

            if ctx.isOpen(path) {
                report.kept.append(CleanupKept(path: path, rule: .temp, reason: .open))
                continue
            }
            switch inspect(URL(fileURLWithPath: path), newerThan: cutoff) {
            case .cancelled:
                return
            case .gone:
                continue
            case .active:
                report.kept.append(CleanupKept(path: path, rule: .temp, reason: .active))
            case .idle(let bytes):
                if ctx.dryRun {
                    report.add(CleanupItem(path: path, rule: .temp, bytes: bytes))
                } else if remove(path, &report) == .removed {
                    report.add(CleanupItem(path: path, rule: .temp, bytes: bytes))
                }
            }
        }
    }

    // MARK: Règle 3 — index de code orphelins

    private static let codeIndexDir = "~/.cache/codebase-memory-mcp"

    /// Les bases `*.db` portent le chemin absolu du projet, sans le « / » initial
    /// et avec « - » pour séparateur. Un projet disparu laisse une base de plusieurs
    /// dizaines de Mo que plus rien ne lira.
    private func cleanCodeIndex(_ ctx: Context, _ report: inout CleanupReport, _ step: (Double) -> Void) {
        let dir = Paths.expand(Cleaner.codeIndexDir)
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: dir) else { return }
        // Les noms commençant par « _ » sont des bases internes de l'outil (_config.db), pas des projets.
        let databases = names.filter { $0.hasSuffix(".db") && !$0.hasPrefix("_") }.sorted()

        let resolver = ProjectResolver()
        let cutoff = ctx.now.addingTimeInterval(-ctx.minAge)

        for (i, name) in databases.enumerated() {
            if isCancelled { return }
            step(Double(i) / Double(databases.count))

            let main = dir + "/" + name
            // Seul « absent » autorise la suppression : « inconnu » (dossier illisible,
            // disque débranché) ne prouve rien.
            switch resolver.resolve(String(name.dropLast(".db".count))) {
            case .exists:
                continue
            case .unknown:
                report.kept.append(CleanupKept(path: main, rule: .codeIndex, reason: .unverifiable))
                continue
            case .absent:
                break
            }

            let files = [main, main + "-wal", main + "-shm"].filter { Cleaner.exists($0) }
            if files.contains(where: { ctx.isOpen($0) }) {
                report.kept.append(CleanupKept(path: main, rule: .codeIndex, reason: .open))
                continue
            }
            var newest = Date.distantPast
            var bytes: Int64 = 0
            for f in files {
                guard let v = try? URL(fileURLWithPath: f).resourceValues(forKeys: Cleaner.keySet) else { continue }
                newest = max(newest, v.contentModificationDate ?? .distantPast)
                bytes += Cleaner.allocated(v)
            }
            if newest > cutoff {
                report.kept.append(CleanupKept(path: main, rule: .codeIndex, reason: .active))
                continue
            }
            if ctx.dryRun {
                report.add(CleanupItem(path: main, rule: .codeIndex, bytes: bytes))
                continue
            }
            // La base d'abord : un journal -wal sans sa base ne sert à rien, mais
            // l'inverse laisserait une base incohérente si la suppression échouait.
            for f in files {
                let result = remove(f, &report)
                if f == main {
                    if result == .failed { break }
                    if result == .removed { report.add(CleanupItem(path: main, rule: .codeIndex, bytes: bytes)) }
                }
            }
        }
    }

    /// Retrouve le dossier d'un projet à partir du nom de sa base. Le décodage
    /// est ambigu — « eventflow-go-kpi » peut être un dossier, ou « kpi » dans
    /// « eventflow-go » — donc on ne devine pas : on parcourt le disque, en
    /// essayant à chaque niveau 1, 2, … jetons joints par « - » contre les entrées
    /// réelles du dossier, avec retour arrière.
    private final class ProjectResolver {
        enum Outcome { case exists, absent, unknown }

        private struct Entry {
            let name: String
            let keys: Set<String>
        }
        private var cache: [String: [Entry]?] = [:]

        /// Noms comparés sans casse, tout caractère hors [a-z0-9_.] devenant « - ».
        /// On fond aussi les tirets consécutifs et ceux des extrémités : l'encodage
        /// d'un nom à espaces ou accents n'est pas connu au caractère près, et se
        /// tromper vers « existe » ne coûte rien, contrairement à l'inverse.
        static func normalize(_ s: String) -> String {
            var out = ""
            var lastDash = true
            for u in s.lowercased().unicodeScalars {
                if (u >= "a" && u <= "z") || (u >= "0" && u <= "9") || u == "_" || u == "." {
                    out.unicodeScalars.append(u)
                    lastDash = false
                } else if !lastDash {
                    out.append("-")
                    lastDash = true
                }
            }
            if out.hasSuffix("-") { out.removeLast() }
            return out
        }

        func resolve(_ encoded: String) -> Outcome {
            let tokens = encoded.split(separator: "-").map(String.init)
            guard !tokens.isEmpty else { return .unknown }
            return resolve(in: "/", tokens: tokens[...])
        }

        private func entries(of dir: String) -> [Entry]? {
            if let cached = cache[dir] { return cached }
            let listed = (try? FileManager.default.contentsOfDirectory(atPath: dir)).map { names in
                names.map { name in
                    // Variante sans accents, pour un encodeur qui aurait ramené « é » à « e ».
                    let folded = name.folding(options: .diacriticInsensitive, locale: nil)
                    return Entry(name: name, keys: [Self.normalize(name), Self.normalize(folded)])
                }
            }
            cache[dir] = listed
            return listed
        }

        private func resolve(in dir: String, tokens: ArraySlice<String>) -> Outcome {
            guard let entries = entries(of: dir) else { return .unknown }
            var unknown = false

            for k in 1...tokens.count {
                let target = Self.normalize(tokens.prefix(k).joined(separator: "-"))
                guard !target.isEmpty else { continue }
                for entry in entries where entry.keys.contains(target) {
                    if k == tokens.count { return .exists }
                    let child = (dir == "/" ? "" : dir) + "/" + entry.name
                    var isDir: ObjCBool = false
                    guard FileManager.default.fileExists(atPath: child, isDirectory: &isDir), isDir.boolValue else { continue }
                    switch resolve(in: child, tokens: tokens.dropFirst(k)) {
                    case .exists:  return .exists
                    case .unknown: unknown = true
                    case .absent:  break
                    }
                }
            }
            // Un volume externe débranché a disparu de /Volumes avec ses projets :
            // son absence n'est pas celle du projet.
            if dir == "/Volumes" { unknown = true }
            return unknown ? .unknown : .absent
        }
    }

    // MARK: Règle 4 — node_modules des projets inactifs

    private static let skippedProjectDirs: Set<String> = ["node_modules", ".git", "dist", "build", ".next"]
    private static let searchDepth = 5
    private static let projectDepth = 3

    /// Pourquoi c'est sûr : npm réinstalle node_modules à partir de package.json
    /// et du fichier de verrouillage. On ne le supprime donc que si le projet est
    /// bien un projet npm, et s'il dort depuis longtemps — aucun fichier modifié
    /// depuis `nodeModulesIdleDays`, installation récente comprise.
    private func cleanNodeModules(_ config: Config, _ ctx: Context, _ report: inout CleanupReport,
                                  _ step: (Double) -> Void) {
        let fm = FileManager.default
        let idleCutoff = ctx.now.addingTimeInterval(-TimeInterval(max(1, config.nodeModulesIdleDays)) * 86400)
        let activeCutoff = ctx.now.addingTimeInterval(-ctx.minAge)

        // 1. Recherche : on ne descend ni dans un node_modules, ni dans un dossier caché.
        var found: [(url: URL, root: String)] = []
        for (i, raw) in config.nodeModulesRoots.enumerated() {
            if isCancelled { return }
            step(0.3 * Double(i) / Double(max(config.nodeModulesRoots.count, 1)))
            let root = (Paths.expand(raw) as NSString).standardizingPath
            var isDir: ObjCBool = false
            guard root != "/", fm.fileExists(atPath: root, isDirectory: &isDir), isDir.boolValue,
                  let walker = fm.enumerator(at: URL(fileURLWithPath: root),
                                             includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey],
                                             options: [], errorHandler: { _, _ in true }) else { continue }
            var visited = 0
            while let url = walker.nextObject() as? URL {
                visited += 1
                if visited & 0xFF == 0, isCancelled { return }
                guard let v = try? url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
                      v.isDirectory == true, v.isSymbolicLink != true else { continue }
                let name = url.lastPathComponent
                if name == "node_modules" {
                    found.append((url, root))
                    walker.skipDescendants()
                } else if name.hasPrefix(".") || walker.level >= Cleaner.searchDepth {
                    walker.skipDescendants()
                }
            }
        }

        // 2. Examen de chaque dossier trouvé, du moins coûteux au plus coûteux.
        for (i, entry) in found.enumerated() {
            if isCancelled { return }
            step(0.3 + 0.7 * Double(i) / Double(found.count))

            let nm = entry.url
            let project = nm.deletingLastPathComponent()
            // Défense en profondeur : la recherche ne descend pas dans les dossiers cachés,
            // mais la suppression ne doit pas en dépendre.
            let relative = nm.path.dropFirst(entry.root.count).split(separator: "/")
            guard !relative.contains(where: { $0.hasPrefix(".") }),
                  Cleaner.exists(project.appendingPathComponent("package.json").path) else { continue }

            if ctx.isOpen(nm.path) {
                report.kept.append(CleanupKept(path: nm.path, rule: .nodeModules, reason: .open))
                continue
            }
            let projectActive = hasRecentFile(in: project, since: idleCutoff)
            if isCancelled { return }
            // La date de node_modules lui-même trahit une installation récente
            // qui n'a pas modifié le fichier de verrouillage.
            let installed = (try? nm.resourceValues(forKeys: [.contentModificationDateKey]))?
                .contentModificationDate ?? .distantPast
            if projectActive || installed > idleCutoff {
                report.kept.append(CleanupKept(path: nm.path, rule: .nodeModules, reason: .projectActive))
                continue
            }
            switch inspect(nm, newerThan: activeCutoff) {
            case .cancelled:
                return
            case .gone:
                continue
            case .active:
                report.kept.append(CleanupKept(path: nm.path, rule: .nodeModules, reason: .active))
            case .idle(let bytes):
                if ctx.dryRun {
                    report.add(CleanupItem(path: nm.path, rule: .nodeModules, bytes: bytes))
                } else if remove(nm.path, &report) == .removed {
                    report.add(CleanupItem(path: nm.path, rule: .nodeModules, bytes: bytes))
                }
            }
        }
    }

    /// Un fichier du projet a-t-il changé depuis `cutoff` ? Trois niveaux de
    /// profondeur suffisent à voir le travail en cours, sans parcourir des
    /// artefacts régénérables qui changent à chaque build.
    private func hasRecentFile(in project: URL, since cutoff: Date) -> Bool {
        let wanted: Set<URLResourceKey> = [.contentModificationDateKey, .isRegularFileKey,
                                           .isDirectoryKey, .isSymbolicLinkKey]
        guard let walker = FileManager.default.enumerator(
            at: project, includingPropertiesForKeys: Array(wanted), options: [],
            errorHandler: { _, _ in true }) else { return true }
        var visited = 0
        while let url = walker.nextObject() as? URL {
            visited += 1
            // Annulé en cours de route : on répond « actif », la réponse sûre ; l'appelant
            // vérifie de toute façon l'annulation avant d'en tirer une conclusion.
            if visited & 0xFF == 0, isCancelled { return true }
            guard let v = try? url.resourceValues(forKeys: wanted) else { continue }
            if v.isDirectory == true, v.isSymbolicLink != true {
                if Cleaner.skippedProjectDirs.contains(url.lastPathComponent)
                    || walker.level >= Cleaner.projectDepth { walker.skipDescendants() }
                continue
            }
            if v.isRegularFile == true, let m = v.contentModificationDate, m > cutoff { return true }
        }
        return false
    }

    // MARK: Règle 5 — runs Playwright des worktrees

    /// Le seul endroit visé, relatif à la racine d'un worktree, et le seul préfixe
    /// de nom. Volontairement figés : `parallel`, `recipe` et `recipe-runs`, voisins
    /// dans `e2e/test-results`, ne sont pas des runs et ne doivent jamais partir.
    private static let runsSubpath = "e2e/test-results/runs"
    private static let runPrefix = "eventflow-playwright-"

    /// Un run n'a qu'une forme possible : `<worktree>/e2e/test-results/runs/eventflow-playwright-<suffixe>`,
    /// une entrée directe du dossier des runs.
    static func isRunPath(_ path: String, in worktree: String) -> Bool {
        let prefix = worktree + "/" + runsSubpath + "/" + runPrefix
        guard path.hasPrefix(prefix) else { return false }
        let suffix = path.dropFirst(prefix.count)
        return !suffix.isEmpty && !suffix.contains("/")
    }

    /// Un worktree n'est parcouru que s'il est franchement dans le dossier personnel.
    static func isInsideHome(_ path: String) -> Bool {
        let prefix = Paths.home + "/"
        guard path.hasPrefix(prefix) else { return false }
        let parts = path.dropFirst(prefix.count).split(separator: "/")
        return !parts.isEmpty && !parts.contains("..")
    }

    /// Un vrai dossier, à nous : ni lien symbolique, ni dossier d'un autre compte.
    private static func isOwnDirectory(_ path: String) -> Bool {
        var st = stat()
        return lstat(path, &st) == 0 && (st.st_mode & S_IFMT) == S_IFDIR && st.st_uid == getuid()
    }

    /// Chaque suite Playwright laisse un dossier de run (rapport, traces, vidéos)
    /// que Git ignore et que rien ne purge : plusieurs Go par worktree en quelques
    /// jours. On supprime un run entier une fois le délai de conservation passé.
    ///
    /// Pourquoi c'est sûr : un run est un artefact de test, que relancer la suite
    /// régénère. On s'en assure plutôt que de le supposer — la liste des worktrees
    /// vient de Git, pas d'un motif de noms de dossiers, et un run n'est supprimé
    /// que si Git confirme qu'il l'ignore et n'y suit aucun fichier : ce qu'il
    /// verrait comme du travail, commité ou non, reste en place. Le délai se compte depuis le dernier
    /// fichier modifié du run, et le dossier `runs` lui-même n'est jamais touché.
    private func cleanPlaywrightRuns(_ config: Config, _ ctx: Context, _ report: inout CleanupReport,
                                     _ step: (Double) -> Void) {
        let fm = FileManager.default
        let cutoff = ctx.now.addingTimeInterval(-ctx.runAge)

        // 1. Les worktrees de chaque dépôt. Sans la réponse de Git, on ne devine
        //    pas où ils sont : rien n'est supprimé pour ce dépôt.
        var worktrees: [String] = []
        var seen = Set<String>()
        for raw in config.playwrightRunsRepos {
            if isCancelled { return }
            let repo = (Paths.expand(raw.trimmingCharacters(in: .whitespaces)) as NSString).standardizingPath
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: repo, isDirectory: &isDir), isDir.boolValue else { continue }
            guard let listed = self.worktrees(of: repo) else {
                if isCancelled { return }
                report.addError("\(Paths.abbreviate(repo)) : git n'a pas pu lister les worktrees, aucun run n'y est supprimé")
                continue
            }
            for w in listed where seen.insert(w).inserted { worktrees.append(w) }
        }

        // 2. Les runs de chaque worktree.
        for (i, worktree) in worktrees.enumerated() {
            if isCancelled { return }
            step(Double(i) / Double(worktrees.count))

            // Chaque maillon doit être un vrai dossier : un lien symbolique sur le
            // trajet mènerait la suppression hors du worktree.
            var dir = worktree
            var chain = [dir]
            for part in Cleaner.runsSubpath.split(separator: "/") {
                dir += "/" + part
                chain.append(dir)
            }
            guard chain.allSatisfy(Cleaner.isOwnDirectory),
                  let names = try? fm.contentsOfDirectory(atPath: dir) else { continue }
            let runs = names.sorted().map { dir + "/" + $0 }
                .filter { Cleaner.isRunPath($0, in: worktree) && Cleaner.isOwnDirectory($0) }
            guard !runs.isEmpty else { continue }

            func keep(_ path: String, _ reason: KeepReason) {
                report.kept.append(CleanupKept(path: path, rule: .playwrightRuns, reason: reason))
            }
            guard Cleaner.isInsideHome(worktree) else {
                runs.forEach { keep($0, .unverifiable) }
                continue
            }
            guard let ignored = ignoredPaths(in: worktree, among: runs),
                  let tracked = runsWithTrackedFiles(in: worktree) else {
                if isCancelled { return }
                report.addError("\(Paths.abbreviate(worktree)) : git n'a pas pu dire si les runs sont ignorés et non suivis, ils sont gardés")
                runs.forEach { keep($0, .unverifiable) }
                continue
            }

            for path in runs {
                if isCancelled { return }
                guard ignored.contains(path), !tracked.contains(path) else { keep(path, .unverifiable); continue }
                if ctx.isOpen(path) { keep(path, .open); continue }
                switch inspect(URL(fileURLWithPath: path), newerThan: cutoff) {
                case .cancelled:
                    return
                case .gone:
                    continue
                case .active:
                    keep(path, .recent)
                case .idle(let bytes):
                    if ctx.dryRun {
                        report.add(CleanupItem(path: path, rule: .playwrightRuns, bytes: bytes))
                    // Dernier contrôle au moment de supprimer : la forme du chemin, et
                    // toujours un vrai dossier.
                    } else if Cleaner.isRunPath(path, in: worktree), Cleaner.isOwnDirectory(path),
                              remove(path, &report) == .removed {
                        report.add(CleanupItem(path: path, rule: .playwrightRuns, bytes: bytes))
                    }
                }
            }
        }
    }

    /// Les racines de tous les worktrees d'un dépôt, le dépôt principal compris.
    /// `nil` si Git ne répond pas ou si le dossier n'est pas un dépôt.
    private func worktrees(of repo: String) -> [String]? {
        guard let r = git(["-C", repo, "worktree", "list", "--porcelain", "-z"]), r.status == 0 else { return nil }
        return r.output.split(separator: "\0").compactMap {
            $0.hasPrefix("worktree ") ? String($0.dropFirst("worktree ".count)) : nil
        }
    }

    /// Parmi `paths`, ceux que Git ignore dans ce worktree. Un chemin suivi par
    /// Git, ou qu'aucune règle d'exclusion ne couvre, n'en fait pas partie. `nil`
    /// si Git échoue. Un nom exotique revient entre guillemets et ne se reconnaît
    /// pas : il compte alors pour non ignoré, donc gardé.
    private func ignoredPaths(in worktree: String, among paths: [String]) -> Set<String>? {
        var ignored = Set<String>()
        var rest = paths[...]
        while !rest.isEmpty {
            let chunk = rest.prefix(200)
            rest = rest.dropFirst(200)
            let relative = chunk.map { String($0.dropFirst(worktree.count + 1)) }
            // 0 : au moins un chemin ignoré ; 1 : aucun ; autre chose : échec.
            guard let r = git(["-C", worktree, "check-ignore", "--"] + relative),
                  r.status == 0 || r.status == 1 else { return nil }
            for line in r.output.split(separator: "\n") { ignored.insert(worktree + "/" + line) }
        }
        return ignored
    }

    /// Les runs qui contiennent au moins un fichier suivi par Git, ajouté de force
    /// malgré la règle d'exclusion : ceux-là ne sont plus de simples artefacts.
    /// `nil` si Git échoue.
    private func runsWithTrackedFiles(in worktree: String) -> Set<String>? {
        guard let r = git(["-C", worktree, "ls-files", "-z", "--", Cleaner.runsSubpath]), r.status == 0 else { return nil }
        let prefix = Cleaner.runsSubpath + "/"
        var runs = Set<String>()
        for file in r.output.split(separator: "\0") where file.hasPrefix(prefix) {
            if let name = file.dropFirst(prefix.count).split(separator: "/").first {
                runs.insert(worktree + "/" + prefix + name)
            }
        }
        return runs
    }

    private static let gitCandidates = ["/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git"]

    /// Lance Git et rend son code de sortie et sa sortie standard. Chemin absolu :
    /// lancée par le Finder, l'application n'a pas le PATH d'un terminal. `nil`
    /// si Git est introuvable, ou arrêté par l'annulation ou après trente secondes.
    private func git(_ arguments: [String]) -> (status: Int32, output: String)? {
        guard let tool = Cleaner.gitCandidates.first(where: {
            FileManager.default.isExecutableFile(atPath: $0)
        }) else { return nil }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: tool)
        p.arguments = arguments
        // Lancé depuis un hook ou un autre dépôt, on hériterait de son contexte.
        var env = ProcessInfo.processInfo.environment
        for key in ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"] { env[key] = nil }
        env["GIT_OPTIONAL_LOCKS"] = "0"
        p.environment = env
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        p.standardInput = FileHandle.nullDevice
        do { try p.run() } catch { return nil }

        let stopped = StopFlag()
        let started = Date()
        let watchdog = DispatchSource.makeTimerSource(queue: .global(qos: .utility))
        watchdog.schedule(deadline: .now() + 0.5, repeating: 0.5)
        watchdog.setEventHandler {
            if self.isCancelled || Date().timeIntervalSince(started) > 30 {
                stopped.set()
                p.terminate()
            }
        }
        watchdog.resume()

        // Lire avant d'attendre : un tube plein bloquerait le processus fils.
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        watchdog.cancel()
        guard !stopped.isSet else { return nil }
        return (p.terminationStatus, String(decoding: data, as: UTF8.self))
    }
}
