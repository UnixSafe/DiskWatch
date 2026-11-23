import Foundation

/// `DiskWatch --clean [--dry-run] [--urgent]` : un passage de nettoyage depuis le
/// terminal, sans démarrer l'application. Utile pour un cron, ou pour voir ce
/// qu'un passage supprimerait avant de le laisser faire.
///
/// Le mode est explicite et ne regarde pas l'interrupteur « automatique » des
/// réglages : celui-ci gouverne les déclenchements en arrière-plan, pas une
/// demande à la main. Les règles activées, elles, sont respectées.
enum CleanupCLI {
    static let usage = "Usage : DiskWatch --clean [--dry-run] [--urgent]"

    /// Code de sortie : 0 si le passage est allé à son terme, 1 s'il a été
    /// abandonné (lsof indisponible), 2 pour un argument inconnu.
    static func run(_ args: [String]) -> Int32 {
        let known: Set<String> = ["--clean", "--dry-run", "--urgent"]
        if let bad = args.dropFirst().first(where: { !known.contains($0) }) {
            FileHandle.standardError.write(Data("Argument inconnu : \(bad)\n\(usage)\n".utf8))
            return 2
        }
        let dryRun = args.contains("--dry-run")
        let urgent = args.contains("--urgent")

        let store = Store()
        let config = store.loadConfig()
        let report = Cleaner().run(config: config, urgent: urgent, dryRun: dryRun)

        // Même règle que dans l'application : un passage abandonné n'est pas un passage.
        if !dryRun, report.status != .aborted {
            store.appendCleanup(report.record)
        }
        print(text(report, config: config))
        return report.status == .aborted ? 1 : 0
    }

    // MARK: Rapport

    static func text(_ r: CleanupReport, config: Config) -> String {
        let date = DateFormatter()
        date.locale = Fmt.locale
        date.dateStyle = .medium
        date.timeStyle = .short

        var out: [String] = []
        out.append("DiskWatch — nettoyage, \(date.string(from: r.date))")
        out.append(r.dryRun ? "Mode : aperçu, rien n'est supprimé" : "Mode : passage réel")
        let age = r.urgent && r.cacheAgeHours != r.minAgeHours
            ? "\(r.minAgeHours) h, caches \(r.cacheAgeHours) h (urgence)"
            : "\(r.minAgeHours) h"
        out.append("Âge minimal : \(age)")
        if config.isEnabled(.playwrightRuns) {
            let shortened = r.urgent && r.runAgeHours < 24 * max(1, config.playwrightRunsMaxAgeDays)
            out.append("Runs Playwright : gardés \(span(r.runAgeHours))" + (shortened ? " (urgence)" : ""))
        }
        let active = CleanupRule.allCases.filter { config.isEnabled($0) }.map(\.label)
        out.append("Règles : " + (active.isEmpty ? "aucune" : active.joined(separator: ", ")))
        if let before = r.freeBefore {
            let after = r.dryRun ? "" : r.freeAfter.map { ", \(Fmt.size($0)) après" } ?? ""
            out.append("Espace libre : \(Fmt.size(before)) avant\(after)")
        }
        out.append("Durée : \(Fmt.duration(max(r.duration, 1)))")
        switch r.status {
        case .completed: break
        case .cancelled: out.append("Passage interrompu : résultat partiel")
        case .aborted:   out.append("Passage abandonné : rien n'a été supprimé")
        }

        // Total par règle
        out.append("")
        out.append(r.dryRun ? "Supprimable, par règle" : "Libéré, par règle")
        for rule in CleanupRule.allCases where config.isEnabled(rule) {
            let n = r.items.filter { $0.rule == rule }.reduce(0) { $0 + $1.count }
            out.append("  " + pad(rule.label, 36) + padLeft(Fmt.bytes(r.bytes(rule)), 10) + "  \(n) élément\(n > 1 ? "s" : "")")
        }
        out.append("  " + pad("Total", 36) + padLeft(Fmt.bytes(r.totalBytes), 10))

        // Éléments
        out.append("")
        out.append((r.dryRun ? "À supprimer" : "Supprimés") + " (\(r.items.count) entrée\(r.items.count > 1 ? "s" : ""))")
        for item in r.items {
            let more = item.count > 1 ? "  [\(item.count) fichiers]" : ""
            out.append("  " + padLeft(Fmt.bytes(item.bytes), 10) + "  " + pad(item.rule.label, 24) + "  " + item.display + more)
        }
        if r.items.isEmpty { out.append("  (rien)") }

        // Gardés
        out.append("")
        out.append("Gardés (\(r.kept.count) entrée\(r.kept.count > 1 ? "s" : ""))")
        for k in r.kept {
            let more = k.count > 1 ? "  [\(k.count) fichiers]" : ""
            out.append("  " + pad(k.reason.label, 14) + "  " + pad(k.rule.label, 24) + "  " + k.display + more)
        }
        if r.kept.isEmpty { out.append("  (rien)") }

        // Erreurs
        out.append("")
        out.append("Erreurs (\(r.errors.count + r.errorOverflow))")
        for e in r.errors { out.append("  " + e) }
        if r.errorOverflow > 0 { out.append("  … et \(r.errorOverflow) autres") }
        if r.errors.isEmpty { out.append("  (aucune)") }

        return out.joined(separator: "\n")
    }

    /// « 7 jours » quand le compte tombe juste, sinon des heures.
    private static func span(_ hours: Int) -> String {
        hours % 24 == 0 ? "\(hours / 24) jour\(hours > 24 ? "s" : "")" : "\(hours) h"
    }

    private static func pad(_ s: String, _ width: Int) -> String {
        s.padding(toLength: max(width, s.count), withPad: " ", startingAt: 0)
    }

    private static func padLeft(_ s: String, _ width: Int) -> String {
        String(repeating: " ", count: max(0, width - s.count)) + s
    }
}
