import Foundation
import AppKit
import SwiftUI
import Combine

/// Source de vérité unique de l'interface. Tout passe par le thread principal :
/// seules les mesures `du` partent sur une file de travail.
@MainActor
final class AppState: ObservableObject {

    @Published private(set) var trend = Trend()
    @Published private(set) var history: [Sample] = []
    @Published private(set) var rows: [FolderRow] = []
    @Published private(set) var lastScan: Date?
    @Published private(set) var previousScan: Date?
    @Published private(set) var isScanning = false
    @Published private(set) var scanProgress: Double = 0
    @Published private(set) var notificationsWorking = true
    @Published private(set) var isCleaning = false
    @Published private(set) var cleanupProgress: Double = 0
    @Published private(set) var cleanupStopping = false
    @Published private(set) var lastCleanup: CleanupRecord?
    @Published private(set) var cleanupPreview: CleanupReport?

    @Published var config = Config() {
        didSet { onConfigChange(from: oldValue) }
    }

    private let store = Store()
    private let notifier = Notifier()
    private var scanner = FolderScanner()
    private var cleaner = Cleaner()
    private var state = AlertState()
    private var folders = FolderStore()

    private var sampleTimer: Timer?
    private var scanTimer: Timer?
    private var firstCleanupTimer: Timer?
    private var suppressPersist = false

    private var startedAt = Date()
    /// Fin du dernier passage réel, même interrompu ou vide : sans elle, un passage
    /// arrêté à la main reprendrait au relevé suivant, cinq minutes plus tard.
    private var lastCleanupAttempt: Date?

    /// Au démarrage de session la machine charge ses applications : le premier
    /// nettoyage attend deux minutes plutôt que de s'ajouter à la rafale.
    private static let firstCleanupDelay: TimeInterval = 120
    /// Entre deux nettoyages d'urgence, une heure : le disque peut rester bas
    /// longtemps sans que relancer le même passage n'y change rien.
    private static let urgentCleanupGap: TimeInterval = 3600
    /// En deçà, un nettoyage automatique ne vaut pas une notification.
    private static let notifiableCleanup: Int64 = 1_000_000_000

    var severity: Severity {
        Severity.of(freeGo: Fmt.go(trend.free), thresholds: config.sortedThresholds)
    }

    // MARK: Démarrage

    func start() {
        startedAt = Date()
        suppressPersist = true
        config = store.loadConfig()
        suppressPersist = false

        state = store.loadState()
        history = store.pruneHistory(retentionDays: config.historyRetentionDays)
        lastCleanup = store.pruneCleanups(retentionDays: config.historyRetentionDays).max { $0.t < $1.t }
        folders = store.loadFolders()
        refreshRows()
        notifier.setup()

        takeSample()
        scheduleTimers()
        // Le relevé ci-dessus tombe dans le délai de grâce ; ce rendez-vous
        // déclenche le premier passage une fois celui-ci écoulé.
        firstCleanupTimer = Timer.scheduledTimer(withTimeInterval: Self.firstCleanupDelay, repeats: false) { [weak self] _ in
            Task { @MainActor in self?.autoCleanIfDue() }
        }

        let stale = folders.current.map {
            Date().timeIntervalSince($0.date) > Double(config.scanIntervalHours) * 3600
        } ?? true
        if stale { scan() }
    }

    func shutdown() {
        sampleTimer?.invalidate()
        scanTimer?.invalidate()
        firstCleanupTimer?.invalidate()
        scanner.cancel()
        cleaner.cancel()
    }

    private func onConfigChange(from old: Config) {
        guard !suppressPersist, config != old else { return }
        store.save(config)
        if config.sampleIntervalMinutes != old.sampleIntervalMinutes
            || config.scanIntervalHours != old.scanIntervalHours {
            scheduleTimers()
        }
        if config.watchedPaths != old.watchedPaths { scan() }
        objectWillChange.send()
    }

    private func scheduleTimers() {
        sampleTimer?.invalidate()
        scanTimer?.invalidate()

        let s = TimeInterval(max(1, config.sampleIntervalMinutes) * 60)
        sampleTimer = Timer.scheduledTimer(withTimeInterval: s, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.takeSample() }
        }
        sampleTimer?.tolerance = s * 0.2

        let h = TimeInterval(max(1, config.scanIntervalHours) * 3600)
        scanTimer = Timer.scheduledTimer(withTimeInterval: h, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.scan() }
        }
        scanTimer?.tolerance = 300
    }

    // MARK: Relevés

    func takeSample() {
        guard let sample = Disk.sample() else { return }
        history.append(sample)
        store.append(sample)
        trend = Analyzer.trend(history)
        evaluateSpaceAlerts()
        autoCleanIfDue()
    }

    /// Historique restreint à une fenêtre, pour le graphique.
    func window(hours: Double) -> [Sample] {
        let cutoff = Date().timeIntervalSince1970 - hours * 3600
        return history.filter { $0.t >= cutoff }
    }

    // MARK: Mesure des dossiers

    func scan() {
        guard !isScanning, !config.watchedPaths.isEmpty else { return }
        isScanning = true
        scanProgress = 0
        let paths = config.watchedPaths
        let scanner = self.scanner

        Task.detached(priority: .utility) {
            let sizes = scanner.scan(paths) { done, total in
                Task { @MainActor [weak self] in
                    self?.scanProgress = total > 0 ? Double(done) / Double(total) : 0
                }
            }
            await MainActor.run { [weak self] in
                self?.finishScan(sizes)
            }
        }
    }

    func cancelScan() {
        scanner.cancel()
        scanner = FolderScanner()
        isScanning = false
        scanProgress = 0
    }

    private func finishScan(_ sizes: [String: Int64]) {
        isScanning = false
        scanProgress = 0
        guard !sizes.isEmpty else { return }
        folders.previous = folders.current
        folders.current = Snapshot(t: Date().timeIntervalSince1970, sizes: sizes)
        store.save(folders)
        refreshRows()
        evaluateFolderAlerts()
    }

    private func refreshRows() {
        rows = Analyzer.rows(folders)
        lastScan = folders.current?.date
        previousScan = folders.previous?.date
    }

    // MARK: Nettoyage

    /// Passage réel. `auto` distingue un déclenchement de l'application d'un clic ;
    /// `urgent` abaisse l'âge minimal des caches (voir `Cleaner`).
    func clean(auto: Bool = false, urgent: Bool = false) {
        runCleanup(dryRun: false, auto: auto, urgent: urgent)
    }

    /// Même parcours qu'un passage réel, sans rien supprimer. Le résultat arrive
    /// dans `cleanupPreview`.
    func previewCleanup() {
        runCleanup(dryRun: true, auto: false, urgent: false)
    }

    /// L'arrêt est pris en compte entre deux entrées, pas instantanément : le temps
    /// de finir la suppression en cours, l'interface affiche « Arrêt… ».
    func cancelCleanup() {
        guard isCleaning else { return }
        cleanupStopping = true
        cleaner.cancel()
    }

    private func runCleanup(dryRun: Bool, auto: Bool, urgent: Bool) {
        guard !isCleaning else { return }
        isCleaning = true
        cleanupStopping = false
        cleanupProgress = 0
        let cleaner = Cleaner()
        self.cleaner = cleaner
        let config = self.config

        Task.detached(priority: .utility) {
            let report = cleaner.run(config: config, urgent: urgent, dryRun: dryRun, auto: auto) { fraction in
                Task { @MainActor [weak self] in
                    // Une mise à jour tardive ne doit pas rallumer la barre d'un passage terminé.
                    guard let self, self.isCleaning else { return }
                    self.cleanupProgress = fraction
                }
            }
            await MainActor.run { [weak self] in
                self?.finishCleanup(report)
            }
        }
    }

    private func finishCleanup(_ report: CleanupReport) {
        isCleaning = false
        cleanupStopping = false
        cleanupProgress = 0

        if report.dryRun {
            // Un aperçu interrompu est partiel : mieux vaut n'en rien montrer.
            if report.status != .cancelled { cleanupPreview = report }
            return
        }

        cleanupPreview = nil
        lastCleanupAttempt = Date()
        // Un passage abandonné n'a rien fait, et un passage interrompu avant la
        // première suppression non plus : ni l'un ni l'autre ne mérite une ligne.
        if report.status == .completed || (report.status == .cancelled && report.itemCount > 0) {
            let record = report.record
            store.appendCleanup(record)
            lastCleanup = record
        }
        takeSample()
        notifyCleanup(report)
    }

    private func notifyCleanup(_ r: CleanupReport) {
        let freed = r.totalBytes
        // Un passage automatique ne dérange que s'il a vraiment servi.
        if r.auto && freed < Self.notifiableCleanup { return }

        if r.status == .aborted {
            notify("Nettoyage impossible", r.errors.first ?? "Aucune suppression n'a eu lieu.")
            return
        }
        let title = r.status == .cancelled ? "Nettoyage interrompu"
            : r.urgent ? "Nettoyage d'urgence"
            : r.auto ? "Nettoyage automatique" : "Nettoyage terminé"

        var body: String
        if freed > 0 {
            let top = r.rulesByBytes.prefix(2).map { "\($0.rule.label) \(Fmt.bytes($0.bytes))" }
            body = "\(Fmt.bytes(freed)) libérés — \(top.joined(separator: ", ")). Il reste \(Fmt.size(trend.free))."
        } else {
            body = "Rien à nettoyer."
        }
        let errors = r.errors.count + r.errorOverflow
        if errors > 0 { body += " \(errors) erreur\(errors > 1 ? "s" : "")." }
        notify(title, body)
    }

    /// Dernière trace d'un passage : le plus tardif de la fin du dernier passage
    /// réel et de la date de son enregistrement.
    private var cleanupReference: Date? {
        [lastCleanup?.date, lastCleanupAttempt].compactMap { $0 }.max()
    }

    private var canCleanAutomatically: Bool {
        config.cleanupEnabled && !isCleaning && CleanupRule.allCases.contains { config.isEnabled($0) }
    }

    private func autoCleanIfDue() {
        guard canCleanAutomatically,
              Date().timeIntervalSince(startedAt) >= Self.firstCleanupDelay else { return }
        if let last = cleanupReference,
           Date().timeIntervalSince(last) < Double(config.cleanupIntervalHours) * 3600 { return }
        clean(auto: true, urgent: false)
    }

    /// Appelé quand un seuil vient d'être franchi ou qu'une chute rapide est
    /// signalée : c'est le moment où quelques Go comptent, on n'attend pas la
    /// prochaine échéance.
    private func urgentCleanIfAllowed() {
        guard config.cleanOnLowSpace, canCleanAutomatically else { return }
        if let last = cleanupReference,
           Date().timeIntervalSince(last) < Self.urgentCleanupGap { return }
        clean(auto: true, urgent: true)
    }

    // MARK: Alertes

    private func notify(_ title: String, _ body: String) {
        guard config.notificationsEnabled else { return }
        notifier.send(title: title, body: body)
    }

    private func evaluateSpaceAlerts() {
        let now = Date().timeIntervalSince1970
        let freeGo = Fmt.go(trend.free)
        let thresholds = config.sortedThresholds
        let breached = thresholds.filter { freeGo < $0 }.min()
        var needsRoom = false

        // Réarmement d'abord : l'espace est remonté nettement au-dessus du
        // dernier seuil notifié, on autorise une nouvelle alerte plus tard.
        if let last = state.lastLevelGo, freeGo > last * 1.08 {
            state.lastLevelGo = breached
        }

        if let b = breached, state.lastLevelGo == nil || b < state.lastLevelGo! {
            notify("Espace disque faible",
                   "Seuil de \(Int(b)) Go franchi — il reste \(Fmt.size(trend.free)).")
            state.lastLevelGo = b
            needsRoom = true
        }

        if let d = trend.delta1h, Fmt.go(-d) >= config.spikeGoPerHour,
           now - (state.lastSpikeAt ?? 0) > 1800 {
            notify("Chute rapide d'espace disque",
                   "\(Fmt.delta(d)) en 1 h — il reste \(Fmt.size(trend.free)). Analyse des dossiers lancée.")
            state.lastSpikeAt = now
            scan()
            needsRoom = true
        }

        if let d = trend.delta24h, Fmt.go(-d) >= config.dailyDropGo,
           now - (state.lastDailyAt ?? 0) > 86400 {
            notify("Espace disque en baisse continue",
                   "\(Fmt.delta(d)) sur 24 h — il reste \(Fmt.size(trend.free)).")
            state.lastDailyAt = now
        }

        store.save(state)
        if needsRoom { urgentCleanIfAllowed() }
    }

    private func evaluateFolderAlerts() {
        guard let current = folders.current, let previous = folders.previous else { return }
        guard current.t - previous.t > 180 else { return }
        let now = Date().timeIntervalSince1970

        for row in rows {
            guard let delta = row.delta, Fmt.go(delta) >= config.folderGrowthGo else { continue }
            guard now - (state.folderNotifiedAt[row.path] ?? 0) > 21600 else { continue }
            notify("Dossier en forte croissance",
                   "\(row.full) : \(Fmt.delta(delta)) → \(Fmt.size(row.size))")
            state.folderNotifiedAt[row.path] = now
        }
        store.save(state)
    }

    // MARK: Actions de l'interface

    func copyReport() {
        var lines: [String] = []
        lines.append("DiskWatch — " + DateFormatter.localizedString(from: Date(), dateStyle: .medium, timeStyle: .short))
        lines.append("Volume : \(Fmt.size(trend.free)) libres sur \(Fmt.size(trend.total)) (\(Fmt.percent(trend.usedRatio)) occupé)")
        if let d = trend.delta1h  { lines.append("Variation 1 h  : \(Fmt.delta(d))") }
        if let d = trend.delta24h { lines.append("Variation 24 h : \(Fmt.delta(d))") }
        if let d = trend.delta7d  { lines.append("Variation 7 j  : \(Fmt.delta(d))") }
        if let r = trend.ratePerHour { lines.append("Tendance 3 h   : \(Fmt.rate(r))") }
        if let t = trend.timeToFull  { lines.append("Saturation dans : \(Fmt.duration(t)) à ce rythme") }
        lines.append("Échantillons   : \(history.count)")
        lines.append(cleanupReportLine)

        if !rows.isEmpty, let scan = lastScan {
            lines.append("")
            lines.append("Dossiers surveillés (mesurés \(Fmt.age(scan))) :")
            for r in rows {
                let d = r.delta.map { "  (\(Fmt.delta($0)))" } ?? ""
                lines.append("  \(Fmt.size(r.size))\t\(r.full)\(d)")
            }
        }

        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(lines.joined(separator: "\n"), forType: .string)
        notify("Rapport copié", "Le rapport DiskWatch est dans le presse-papiers.")
    }

    private var cleanupReportLine: String {
        let last = lastCleanup.map { "dernier \(Fmt.age($0.date)), \($0.freedText)" }
        guard config.cleanupEnabled else {
            return "Nettoyage auto : désactivé" + (last.map { " — " + $0 } ?? "")
        }
        return "Nettoyage auto : toutes les \(config.cleanupIntervalHours) h — " + (last ?? "jamais lancé")
    }

    func revealDataFolder() {
        NSWorkspace.shared.selectFile(store.configURL.path, inFileViewerRootedAtPath: store.dir.path)
    }

    func resetConfig() {
        config = Config()
    }
}
