"""CLI entrypoint for LimbusSkinManager."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..app import ManagerService
from ..core.models import ProgressEvent


def _print_progress(ev: ProgressEvent) -> None:
    if ev.total > 0:
        print(f"[{ev.phase} {ev.current}/{ev.total}] {ev.message}")
    else:
        print(f"[{ev.phase}] {ev.message}")


def _cmd_status(svc: ManagerService, args: argparse.Namespace) -> int:
    status = svc.get_status(include_catalog=True)
    if args.json_output:
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0

    print(f"=== LimbusSkinManager v{status['app_version']} | Environment Status ===")
    print(f"Workspace      : {status['workspace_root']}")
    print(f"Game Root      : {status['game_root']} [{'OK' if status['game_root_ok'] else 'MISSING'}]")
    print(f"Unity Version  : {status['unity_version']}")
    ls = status["lang_status"]
    print(f"Localization   : {ls['active_lang'] or '(none)'} ver={ls['version'] or 'N/A'}")
    print(f"Catalog Cache  : {status['cached_bundles']} / {status['total_bundles']} cached")
    print(f"Game Process   : {'RUNNING' if status['game_running'] else 'Stopped'}")
    integ = status["integrity"]
    print(f"Integrity      : {integ['status']}")
    if integ.get("washed_targets"):
        print(f"Washed Targets : {', '.join(integ['washed_targets'])}")
    if integ.get("externally_modified_targets"):
        print(f"Externally Updated    : {', '.join(integ['externally_modified_targets'])}")
    if integ.get("stale_catalog_targets"):
        print(f"Stale Catalog Targets : {', '.join(integ['stale_catalog_targets'])}")
    print(f"Core Mods ({len(status['core_mods'])}):")
    for m in status["core_mods"]:
        print(
            f"  - {m['dir_name']} (v{m['schema_version']}, PID={m['pid']}, cached={m['cached']}, "
            f"illust={m['illust_tier']}, mirror={m['combo_mirror_hosts']}, "
            f"lang={m['has_lang']}, shared_loc={m['has_shared_optional_locale']}, wavs={m['voice_count']})"
        )
    return 0


def _resolve_mod_list(args: argparse.Namespace) -> list[str] | None:
    mods_csv = str(getattr(args, "mods", "") or "").strip()
    single = str(getattr(args, "mod", "") or "").strip()
    if mods_csv:
        return [x.strip() for x in mods_csv.split(",") if x.strip()]
    if single:
        return [single]
    return None


def _cmd_plan(svc: ManagerService, args: argparse.Namespace) -> int:
    plan = svc.plan_apply(
        _resolve_mod_list(args),
        apply_lang=not args.no_lang,
        apply_combo_sync=not args.no_combo_sync,
        apply_voice=not args.no_voice,
        apply_shared_locale=bool(args.shared_locale),
    )
    print(f"Selected Mods  : {[m.dir_name for m in plan.selected_mods]}")
    print(f"Bundle Targets : {[k.storage_key for k in plan.bundle_plans.keys()]}")
    if plan.deferred_shared_fx_plans:
        print(f"Deferred FX    : {[k.storage_key for k in plan.deferred_shared_fx_plans.keys()]}")
    print(f"Shared Locale  : {'ENABLED' if plan.apply_shared_locale else 'Disabled (minimal intrusion)'}")
    print(f"Voice Banks    : {list(plan.voice_bank_wavs.keys())}")
    for w in plan.warnings:
        print(f"[Warn] {w}")
    for c in plan.conflicts:
        print(f"[{c.severity.value.upper()}:{c.code}] {c.message}")
    return 1 if plan.has_blocking_errors else 0


def _cmd_apply(svc: ManagerService, args: argparse.Namespace) -> int:
    try:
        plan, result = svc.execute_apply(
            _resolve_mod_list(args),
            apply_lang=not args.no_lang,
            apply_combo_sync=not args.no_combo_sync,
            apply_voice=not args.no_voice,
            apply_shared_locale=bool(args.shared_locale),
            dry_run=bool(args.build_only),
            progress_cb=_print_progress,
        )
    except RuntimeError as exc:
        print(f"[Blocked] {exc}", file=sys.stderr)
        return 2

    if result is None:
        for c in plan.conflicts:
            print(f"[{c.severity.value.upper()}:{c.code}] {c.message}", file=sys.stderr)
        return 1

    for w in result.warnings:
        print(f"[Warn] {w}")

    if not result.success:
        print(f"[Failed] {result.error_message} (rolled_back={result.rolled_back})", file=sys.stderr)
        return 1

    print(f"[Done] Applied mods: {', '.join(result.applied_mods)} (dry_run={result.dry_run})")
    for b in result.bundle_results:
        key_label = b.target_key.storage_key if b.target_key is not None else f"p{b.personality_id}_{b.role}"
        print(
            f"  Bundle {key_label}: illust={len(b.replaced_illusts)}, "
            f"sd={len(b.replaced_sd_frames)}, partner_sd={len(b.replaced_partner_sd_frames)}, "
            f"fx={len(b.replaced_fx_sprites)}, fx_mat={len(b.replaced_fx_materials)}, "
            f"fx_tex={len(b.replaced_fx_textures)}, "
            f"fx_clone_mat={len(b.cloned_fx_materials)}, fx_clone_node={len(b.cloned_fx_nodes)}, "
            f"fx_nodes={len(b.applied_fx_node_overrides)}, spine_tex={len(b.replaced_spine_textures)}, "
            f"spine_assets={len(b.replaced_spine_assets)}"
        )
    return 0


def _cmd_reapply(svc: ManagerService, _args: argparse.Namespace) -> int:
    try:
        plan, result = svc.reapply_last_profile(progress_cb=_print_progress)
    except Exception as exc:
        print(f"[Error] {exc}", file=sys.stderr)
        return 1
    if result is None:
        for c in plan.conflicts:
            print(f"[{c.severity.value.upper()}:{c.code}] {c.message}", file=sys.stderr)
        return 1
    if not result.success:
        print(f"[Failed] {result.error_message}", file=sys.stderr)
        return 1
    print(f"[Done] Reapplied last profile: {', '.join(result.applied_mods)}")
    return 0


def _cmd_revert(svc: ManagerService, _args: argparse.Namespace) -> int:
    try:
        res = svc.revert_all(progress_cb=_print_progress)
    except RuntimeError as exc:
        print(f"[Blocked] {exc}", file=sys.stderr)
        return 2
    if not res.success:
        print(f"[Failed] {res.error_message}", file=sys.stderr)
        return 1
    print(
        f"[Restored] bundles={len(res.restored_bundles)}, "
        f"langs={len(res.restored_langs)}, voices={len(res.restored_voices)}"
    )
    return 0


def _cmd_inspect(svc: ManagerService, args: argparse.Namespace) -> int:
    cls = svc.inspect_package(Path(args.path))
    print(f"Category   : {cls.category.value}")
    print(f"Spec v2    : {cls.is_v2_pack}")
    print(f"Can Import : {cls.can_import}")
    print(f"Title      : {cls.title}")
    print(f"Detail     : {cls.detail}")
    if cls.pids:
        print(f"PIDs       : {list(cls.pids)}")
    for w in cls.warnings:
        print(f"Warning    : {w}")
    return 0 if cls.can_import else 1


def _cmd_convert_v2(svc: ManagerService, args: argparse.Namespace) -> int:
    try:
        rep = svc.convert_to_v2(
            Path(args.src),
            Path(args.out),
            as_zip=not bool(args.as_dir),
            allow_experimental_fx=bool(args.allow_experimental_fx),
        )
    except Exception as exc:
        print(f"[Error] {exc}", file=sys.stderr)
        return 1

    print(f"[Converted] pack_id={rep.pack_id} -> {rep.output_path}")
    print(f"Skins      : {list(rep.converted_skins)}")
    print(f"Mirrors    : {rep.merged_sync_hosts}")
    print(f"Locale     : exclusive={rep.exclusive_locale_files}, shared_optional={rep.shared_locale_files}")
    print(f"Voices     : {rep.voice_counts_by_skin}")
    for w in rep.warnings:
        print(f"[Warn] {w}")
    return 0


def _cmd_export_diag(svc: ManagerService, args: argparse.Namespace) -> int:
    out = svc.export_diagnostics(Path(args.out))
    print(f"[Exported] {out}")
    return 0


def _cmd_voice(svc: ManagerService, args: argparse.Namespace) -> int:
    if args.voice_action == "status":
        status = svc.get_status(include_catalog=False)
        print(json.dumps(status["integrity"], ensure_ascii=False, indent=2))
        return 0
    res = svc.inspect_voice()
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="limbus-skin-manager", description="LimbusSkinManager CLI")
    p.add_argument("--workspace", type=Path, default=None, help="Override workspace root")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Inspect game path, cache, localization, and integrity")
    p_st.add_argument("--json", dest="json_output", action="store_true")

    p_plan = sub.add_parser("plan", help="Preview resource merge plan and conflicts")
    p_plan.add_argument("--mod", default="")
    p_plan.add_argument("--mods", default="")
    p_plan.add_argument("--no-lang", action="store_true")
    p_plan.add_argument("--no-combo-sync", action="store_true")
    p_plan.add_argument("--no-voice", action="store_true")
    p_plan.add_argument("--shared-locale", action="store_true", help="Enable shared Buff/Keyword locale patches")

    p_app = sub.add_parser("apply", help="Plan, stage, verify, and atomically apply selected skins")
    p_app.add_argument("--mod", default="")
    p_app.add_argument("--mods", default="")
    p_app.add_argument("--no-lang", action="store_true")
    p_app.add_argument("--no-combo-sync", action="store_true")
    p_app.add_argument("--no-voice", action="store_true")
    p_app.add_argument("--shared-locale", action="store_true", help="Enable shared Buff/Keyword locale patches")
    p_app.add_argument("--build-only", action="store_true")

    sub.add_parser("reapply", help="Re-apply last saved skin profile (e.g. after game verify/update)")
    sub.add_parser("revert", help="Restore all patched bundles, lang JSONs, and voice banks to clean vanilla")

    p_ins = sub.add_parser("inspect", help="Classify a skin .zip or extracted folder")
    p_ins.add_argument("path", help="Path to .zip archive or folder")

    p_conv = sub.add_parser("convert-v2", help="Convert a legacy v1 skin package into Spec v2 pure-asset pack")
    p_conv.add_argument("src", help="Source legacy .zip or folder")
    p_conv.add_argument("--out", required=True, help="Destination .zip path or directory (with --dir)")
    p_conv.add_argument("--dir", dest="as_dir", action="store_true", help="Output unpacked directory instead of .zip")
    p_conv.add_argument("--allow-experimental-fx", action="store_true")

    p_diag = sub.add_parser("export-diag", help="Export sanitized diagnostic .zip")
    p_diag.add_argument("--out", default="limbus_diagnostics.zip")

    p_voice = sub.add_parser("voice", help="Voice bank diagnostics")
    p_voice.add_argument("voice_action", choices=["status", "inspect"])
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    svc = ManagerService(workspace_root=args.workspace)
    dispatch = {
        "status": _cmd_status,
        "plan": _cmd_plan,
        "apply": _cmd_apply,
        "reapply": _cmd_reapply,
        "revert": _cmd_revert,
        "inspect": _cmd_inspect,
        "convert-v2": _cmd_convert_v2,
        "export-diag": _cmd_export_diag,
        "voice": _cmd_voice,
    }
    return dispatch[args.cmd](svc, args)


if __name__ == "__main__":
    raise SystemExit(main())
