import Foundation

/// Un relevé ponctuel de l'espace disque.
struct Sample: Codable, Identifiable {
    let t: Double
    let free: Int64
    let total: Int64

    var id: Double { t }
    var date: Date { Date(timeIntervalSince1970: t) }
    var used: Int64 { total - free }
    var usedRatio: Double { total > 0 ? Double(used) / Double(total) : 0 }
}

/// Une mesure complète des dossiers surveillés.
struct Snapshot: Codable {
    var t: Double
    var sizes: [String: Int64]
    var date: Date { Date(timeIntervalSince1970: t) }
}

struct FolderStore: Codable {
    var current: Snapshot?
    var previous: Snapshot?
}

/// Une ligne prête à afficher : taille actuelle et variation depuis la mesure précédente.
struct FolderRow: Identifiable {
    let path: String
    let size: Int64
    let delta: Int64?
    var id: String { path }
    var display: String { Paths.display(path) }
    var full: String { Paths.abbreviate(Paths.expand(path)) }
}

/// Mémoire anti-spam : sans elle, une alerte se répéterait à chaque relevé.
struct AlertState: Codable {
    var lastLevelGo: Double?
    var lastSpikeAt: Double?
    var lastDailyAt: Double?
    var folderNotifiedAt: [String: Double] = [:]

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        lastLevelGo      = try c.decodeIfPresent(Double.self, forKey: .lastLevelGo)
        lastSpikeAt      = try c.decodeIfPresent(Double.self, forKey: .lastSpikeAt)
        lastDailyAt      = try c.decodeIfPresent(Double.self, forKey: .lastDailyAt)
        folderNotifiedAt = try c.decodeIfPresent([String: Double].self, forKey: .folderNotifiedAt) ?? [:]
    }
}

enum MenuBarStyle: String, Codable, CaseIterable, Identifiable {
    case ring, icon, compact, full
    var id: String { rawValue }

    var label: String {
        switch self {
        case .ring:    return "Jauge"
        case .icon:    return "Icône"
        case .compact: return "Icône + nombre"
        case .full:    return "Icône + taille"
        }
    }

    /// Largeurs relevées sur l'élément de barre réel, arrondis compris.
    var hint: String {
        switch self {
        case .ring:    return "Anneau de remplissage, 36 pt — le taux d'occupation d'un coup d'œil"
        case .icon:    return "Disque seul, 36 pt — change de couleur selon la gravité"
        case .compact: return "« 117 », 61 pt — demande un peu de place"
        case .full:    return "« 117 Go », 92 pt — demande une barre dégagée"
        }
    }
}

/// Réglages persistés. Le décodage tolère les clés absentes : un fichier écrit
/// par une version antérieure reste lisible après une mise à jour.
struct Config: Codable, Equatable {
    var sampleIntervalMinutes: Int = 5
    var scanIntervalHours: Int = 6
    var lowSpaceThresholdsGo: [Double] = [60, 30, 15, 7]
    var spikeGoPerHour: Double = 5
    var dailyDropGo: Double = 25
    var folderGrowthGo: Double = 5
    var historyRetentionDays: Int = 60
    var menuBarStyle: MenuBarStyle = .ring
    var notificationsEnabled: Bool = true
    var watchedPaths: [String] = Config.defaultPaths

    // Nettoyage automatique
    var cleanupEnabled: Bool = true
    var cleanupIntervalHours: Int = 24
    var cleanupMinAgeHours: Int = 24
    var cleanOnLowSpace: Bool = true
    var cleanupRules: [String: Bool] = Config.defaultCleanupRules
    var cleanupCachePaths: [String] = Config.defaultCachePaths
    var cleanupTempPatterns: [String] = Config.defaultTempPatterns
    var nodeModulesRoots: [String] = Config.defaultNodeModulesRoots
    var nodeModulesIdleDays: Int = 30
    var playwrightRunsRepos: [String] = Config.defaultPlaywrightRunsRepos
    var playwrightRunsMaxAgeDays: Int = 7

    static let defaultPaths = [
        "~/Documents", "~/Downloads", "~/Library/Caches", "~/Library/Containers",
        "~/.cache", "~/.codex", "~/.claude", "~/.gemini",
    ]

    static let defaultCleanupRules: [String: Bool] = Dictionary(
        uniqueKeysWithValues: CleanupRule.allCases.map { ($0.rawValue, $0.enabledByDefault) })

    static let defaultCachePaths = ["~/Library/Caches/go-build", "~/Library/Caches/staticcheck"]

    /// Noms de premier niveau que laissent les revues, les suites de tests et les
    /// navigateurs pilotés. Des motifs `fnmatch`, volontairement précis : un `*`
    /// seul balaierait tout le dossier temporaire.
    static let defaultTempPatterns = [
        "*gocache*", "*go-cache*", "*staticcheck*", "*.test", "jest_dx", "jest_*",
        "node-compile-cache", "go-build*", "eventflow-*", "remotion-webpack-bundle*",
        "cdp-*", "qa-build-*", "verif-*", "mesure-*", "capture-*", "comparaison-*",
        "essai-*", "dbg-*", "playwright-artifacts-*", "playwright_*_profile-*",
        "playwright-transform-cache-*", "puppeteer_dev_chrome_profile-*",
    ]

    static let defaultNodeModulesRoots = ["~/Documents"]

    /// Dépôts Git dont on parcourt tous les worktrees (`git worktree list`), où
    /// qu'ils soient sous le dossier personnel. Vide par défaut : la règle ne fait
    /// rien tant qu'aucun dépôt n'est listé, et un dépôt absent est ignoré.
    static let defaultPlaywrightRunsRepos: [String] = []

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let d = Config()
        sampleIntervalMinutes = try c.decodeIfPresent(Int.self, forKey: .sampleIntervalMinutes) ?? d.sampleIntervalMinutes
        scanIntervalHours     = try c.decodeIfPresent(Int.self, forKey: .scanIntervalHours) ?? d.scanIntervalHours
        lowSpaceThresholdsGo  = try c.decodeIfPresent([Double].self, forKey: .lowSpaceThresholdsGo) ?? d.lowSpaceThresholdsGo
        spikeGoPerHour        = try c.decodeIfPresent(Double.self, forKey: .spikeGoPerHour) ?? d.spikeGoPerHour
        dailyDropGo           = try c.decodeIfPresent(Double.self, forKey: .dailyDropGo) ?? d.dailyDropGo
        folderGrowthGo        = try c.decodeIfPresent(Double.self, forKey: .folderGrowthGo) ?? d.folderGrowthGo
        historyRetentionDays  = try c.decodeIfPresent(Int.self, forKey: .historyRetentionDays) ?? d.historyRetentionDays
        menuBarStyle          = try c.decodeIfPresent(MenuBarStyle.self, forKey: .menuBarStyle) ?? d.menuBarStyle
        notificationsEnabled  = try c.decodeIfPresent(Bool.self, forKey: .notificationsEnabled) ?? d.notificationsEnabled
        watchedPaths          = try c.decodeIfPresent([String].self, forKey: .watchedPaths) ?? d.watchedPaths
        cleanupEnabled        = try c.decodeIfPresent(Bool.self, forKey: .cleanupEnabled) ?? d.cleanupEnabled
        cleanupIntervalHours  = try c.decodeIfPresent(Int.self, forKey: .cleanupIntervalHours) ?? d.cleanupIntervalHours
        cleanupMinAgeHours    = try c.decodeIfPresent(Int.self, forKey: .cleanupMinAgeHours) ?? d.cleanupMinAgeHours
        cleanOnLowSpace       = try c.decodeIfPresent(Bool.self, forKey: .cleanOnLowSpace) ?? d.cleanOnLowSpace
        // Fusion avec les défauts : une règle ajoutée par une version ultérieure
        // ne doit pas se retrouver désactivée par un fichier qui l'ignore.
        cleanupRules = d.cleanupRules.merging(
            try c.decodeIfPresent([String: Bool].self, forKey: .cleanupRules) ?? [:]) { _, saved in saved }
        cleanupCachePaths     = try c.decodeIfPresent([String].self, forKey: .cleanupCachePaths) ?? d.cleanupCachePaths
        cleanupTempPatterns   = try c.decodeIfPresent([String].self, forKey: .cleanupTempPatterns) ?? d.cleanupTempPatterns
        nodeModulesRoots      = try c.decodeIfPresent([String].self, forKey: .nodeModulesRoots) ?? d.nodeModulesRoots
        nodeModulesIdleDays   = try c.decodeIfPresent(Int.self, forKey: .nodeModulesIdleDays) ?? d.nodeModulesIdleDays
        playwrightRunsRepos   = try c.decodeIfPresent([String].self, forKey: .playwrightRunsRepos) ?? d.playwrightRunsRepos
        playwrightRunsMaxAgeDays = try c.decodeIfPresent(Int.self, forKey: .playwrightRunsMaxAgeDays) ?? d.playwrightRunsMaxAgeDays
    }

    func isEnabled(_ rule: CleanupRule) -> Bool {
        cleanupRules[rule.rawValue] ?? rule.enabledByDefault
    }

    /// Seuils triés du plus permissif au plus sévère, doublons écartés.
    var sortedThresholds: [Double] {
        Array(Set(lowSpaceThresholdsGo)).sorted(by: >)
    }
}

/// Niveau de gravité dérivé de l'espace restant.
enum Severity {
    case normal, warning, critical

    static func of(freeGo: Double, thresholds: [Double]) -> Severity {
        let sorted = thresholds.sorted(by: >)
        guard let first = sorted.first else { return .normal }
        let severe = sorted.count >= 2 ? sorted[1] : first
        if freeGo < severe { return .critical }
        if freeGo < first { return .warning }
        return .normal
    }
}

// MARK: - Nettoyage

/// Les cinq règles de nettoyage. L'identifiant (`rawValue`) est persisté dans
/// les réglages et dans le journal : il ne doit pas changer, contrairement au libellé.
enum CleanupRule: String, Codable, CaseIterable, Identifiable {
    case caches, temp, codeIndex, nodeModules, playwrightRuns
    var id: String { rawValue }

    var label: String {
        switch self {
        case .caches:      return "Caches de compilation"
        case .temp:        return "Restes temporaires"
        case .codeIndex:   return "Index de code orphelins"
        case .nodeModules: return "node_modules des projets inactifs"
        case .playwrightRuns: return "Runs Playwright anciens"
        }
    }

    /// Une phrase, affichée sous l'interrupteur dans les réglages.
    var summary: String {
        switch self {
        case .caches:
            return "Retire les fichiers de cache inutilisés depuis l'âge minimal (3 h en urgence). Ce n'est qu'un cache : ce qui manque est recompilé."
        case .temp:
            return "Supprime, dans /private/tmp et le dossier temporaire, les entrées dont le nom suit l'un des motifs ci-dessous, quand rien ne les utilise."
        case .codeIndex:
            return "Supprime les index de codebase-memory-mcp dont le projet n'existe plus. Dans le doute, par exemple un dossier illisible, rien n'est supprimé."
        case .nodeModules:
            return "Supprime node_modules, que npm réinstalle, dans les projets sans aucune modification depuis le délai choisi."
        case .playwrightRuns:
            return "Supprime, dans chaque worktree des dépôts listés, les dossiers e2e/test-results/runs/eventflow-playwright-* restés intacts plus longtemps que le délai choisi (3 jours en urgence). Les tests les régénèrent ; rien d'autre n'est touché."
        }
    }

    /// Seule celle des node_modules est facultative : elle supprime des dossiers de projet.
    var enabledByDefault: Bool { self != .nodeModules }
}

/// Pourquoi un candidat a été épargné.
enum KeepReason: String, Codable {
    case open, active, projectActive, unverifiable, recent

    var label: String {
        switch self {
        case .open:          return "ouvert"
        case .active:        return "actif"
        case .projectActive: return "projet actif"
        case .unverifiable:  return "non vérifiable"
        case .recent:        return "récent"
        }
    }
}

/// Une entrée supprimée, ou supprimable lors d'un aperçu.
struct CleanupItem: Identifiable {
    let path: String
    let rule: CleanupRule
    let bytes: Int64
    /// Nombre de fichiers regroupés : la règle des caches rend un seul élément par dossier.
    var count: Int = 1

    var id: String { rule.rawValue + "|" + path }
    var display: String { Paths.abbreviate(path) }
}

struct CleanupKept: Identifiable {
    let path: String
    let rule: CleanupRule
    let reason: KeepReason
    var count: Int = 1

    var id: String { rule.rawValue + "|" + reason.rawValue + "|" + path }
    var display: String { Paths.abbreviate(path) }
}

enum CleanupStatus: String {
    case completed
    case cancelled
    /// Passage abandonné sans rien supprimer : la liste des fichiers ouverts
    /// n'a pas pu être établie, et sans elle aucune suppression n'est sûre.
    case aborted
}

/// Résultat complet d'un passage, aperçu compris. Seul `record` est conservé sur disque.
struct CleanupReport {
    var date = Date()
    var dryRun: Bool
    var urgent: Bool
    var auto: Bool
    var minAgeHours: Int
    var cacheAgeHours: Int
    /// Délai de conservation réellement appliqué aux runs Playwright pendant ce passage.
    var runAgeHours: Int = 0
    var status: CleanupStatus = .completed
    var items: [CleanupItem] = []
    var kept: [CleanupKept] = []
    var errors: [String] = []
    /// Erreurs au-delà de la limite de la liste : comptées, pas détaillées.
    var errorOverflow = 0
    var freedByRule: [String: Int64] = [:]
    var freeBefore: Int64?
    var freeAfter: Int64?
    var duration: TimeInterval = 0

    private static let errorLimit = 100

    var totalBytes: Int64 { freedByRule.values.reduce(0, +) }
    var itemCount: Int { items.reduce(0) { $0 + $1.count } }

    func bytes(_ rule: CleanupRule) -> Int64 { freedByRule[rule.rawValue] ?? 0 }

    func keptCount(_ reason: KeepReason) -> Int {
        kept.filter { $0.reason == reason }.reduce(0) { $0 + $1.count }
    }

    /// Les règles qui ont libéré quelque chose, la plus lourde d'abord.
    var rulesByBytes: [(rule: CleanupRule, bytes: Int64)] {
        CleanupRule.allCases
            .map { (rule: $0, bytes: bytes($0)) }
            .filter { $0.bytes > 0 }
            .sorted { $0.bytes > $1.bytes }
    }

    mutating func add(_ item: CleanupItem) {
        items.append(item)
        freedByRule[item.rule.rawValue, default: 0] += item.bytes
    }

    mutating func addError(_ message: String) {
        if errors.count < Self.errorLimit { errors.append(message) } else { errorOverflow += 1 }
    }

    var record: CleanupRecord {
        CleanupRecord(t: date.timeIntervalSince1970, auto: auto, urgent: urgent,
                      freed: totalBytes, count: itemCount, byRule: freedByRule)
    }
}

/// La trace d'un passage réel : une ligne de `cleanups.jsonl`, sans la liste détaillée.
struct CleanupRecord: Codable {
    var t: Double
    var auto: Bool
    var urgent: Bool
    var freed: Int64
    var count: Int
    var byRule: [String: Int64]

    var date: Date { Date(timeIntervalSince1970: t) }

    /// « 291 Mo libérés » — ou, quand le passage n'a rien trouvé, une formule honnête
    /// plutôt qu'un « 0 o libérés » qui sonne comme un échec.
    var freedText: String { freed > 0 ? "\(Fmt.bytes(freed)) libérés" : "rien à nettoyer" }

    init(t: Double, auto: Bool, urgent: Bool, freed: Int64, count: Int, byRule: [String: Int64]) {
        self.t = t; self.auto = auto; self.urgent = urgent
        self.freed = freed; self.count = count; self.byRule = byRule
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        t      = try c.decode(Double.self, forKey: .t)
        auto   = try c.decodeIfPresent(Bool.self, forKey: .auto) ?? false
        urgent = try c.decodeIfPresent(Bool.self, forKey: .urgent) ?? false
        freed  = try c.decodeIfPresent(Int64.self, forKey: .freed) ?? 0
        count  = try c.decodeIfPresent(Int.self, forKey: .count) ?? 0
        byRule = try c.decodeIfPresent([String: Int64].self, forKey: .byRule) ?? [:]
    }

    /// Détail par règle, pour l'infobulle du panneau.
    var detail: String {
        var lines = ["Dernier passage \(Fmt.age(date)) — \(urgent ? "urgence" : auto ? "automatique" : "manuel")"]
        let rules = CleanupRule.allCases
            .map { (rule: $0, bytes: byRule[$0.rawValue] ?? 0) }
            .filter { $0.bytes > 0 }
        if rules.isEmpty {
            lines.append("Rien à nettoyer")
        } else {
            lines += rules.map { "\($0.rule.label) : \(Fmt.bytes($0.bytes))" }
        }
        return lines.joined(separator: "\n")
    }
}
