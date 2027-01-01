from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models import ModManifest


@dataclass(frozen=True)
class SkillRenameRule:
    skill_id: int
    default_name: str | None
    by_level: dict[int, str]
    source_mod: str
    priority: int

    def resolve_for_level(self, level: int, original_name: str) -> str:
        if level in self.by_level:
            return self.by_level[level]
        if self.default_name is not None:
            return self.default_name
        return original_name


@dataclass(frozen=True)
class KeyedTextRule:
    entry_id: str
    value: str
    source_mod: str
    priority: int


@dataclass(frozen=True)
class LangPatchPlan:
    skill_names: list[SkillRenameRule] = field(default_factory=list)
    skill_flavors: list[SkillRenameRule] = field(default_factory=list)
    unit_keywords: list[KeyedTextRule] = field(default_factory=list)
    personality_entries: dict[int, dict[str, Any]] = field(default_factory=dict)
    skill_entries: dict[int, dict[str, Any]] = field(default_factory=dict)
    passive_entries: dict[int, dict[str, Any]] = field(default_factory=dict)
    bubble_entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    illust_cond_entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    voice_dlg_entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    buf_entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    keyword_entries: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def total_rules(self) -> int:
        return (
            len(self.skill_names)
            + len(self.skill_flavors)
            + len(self.unit_keywords)
            + len(self.personality_entries)
            + len(self.skill_entries)
            + len(self.passive_entries)
            + len(self.bubble_entries)
            + len(self.illust_cond_entries)
            + len(self.voice_dlg_entries)
            + len(self.buf_entries)
            + len(self.keyword_entries)
        )


def _iter_locale_records(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict) and item.get("id") is not None]
    if isinstance(raw, dict):
        if isinstance(raw.get("dataList"), list):
            return [item for item in raw["dataList"] if isinstance(item, dict) and item.get("id") is not None]
        records: list[dict[str, Any]] = []
        for k, v in raw.items():
            if isinstance(v, dict):
                rec = dict(v)
                rec.setdefault("id", k)
                records.append(rec)
        return records
    return []


def _collect_skill_field_rules(
    manifests: list[ModManifest],
    attr_name: str,
) -> list[SkillRenameRule]:
    merged: dict[int, SkillRenameRule] = {}
    for m in manifests:
        raw_map = getattr(m, attr_name) or {}
        for sid_str, spec in raw_map.items():
            sid = int(sid_str)
            if isinstance(spec, str):
                rule = SkillRenameRule(
                    skill_id=sid,
                    default_name=spec,
                    by_level={},
                    source_mod=m.mod_id,
                    priority=m.priority,
                )
            elif isinstance(spec, dict):
                by_lvl = {int(k): str(v) for k, v in (spec.get("by_level") or {}).items()}
                default_val = spec.get("default")
                rule = SkillRenameRule(
                    skill_id=sid,
                    default_name=str(default_val) if default_val is not None else None,
                    by_level=by_lvl,
                    source_mod=m.mod_id,
                    priority=m.priority,
                )
            else:
                raise ValueError(f"Invalid {attr_name} entry for {sid_str} in {m.mod_id}")

            prev = merged.get(sid)
            if prev is not None and prev.priority == m.priority:
                raise ValueError(
                    f"Skill ID {sid} ({attr_name}) conflict at same priority {m.priority}: "
                    f"'{prev.source_mod}' vs '{m.mod_id}'"
                )
            merged[sid] = rule
    return list(merged.values())


def _collect_keyed_text_rules(
    manifests: list[ModManifest],
    attr_name: str,
) -> list[KeyedTextRule]:
    merged: dict[str, KeyedTextRule] = {}
    for m in manifests:
        raw_map = getattr(m, attr_name) or {}
        for entry_id, value in raw_map.items():
            if not isinstance(value, str):
                raise ValueError(f"Invalid {attr_name} entry for {entry_id} in {m.mod_id}: expected str")
            prev = merged.get(entry_id)
            if prev is not None and prev.priority == m.priority:
                raise ValueError(
                    f"Entry '{entry_id}' ({attr_name}) conflict at same priority {m.priority}: "
                    f"'{prev.source_mod}' vs '{m.mod_id}'"
                )
            merged[entry_id] = KeyedTextRule(
                entry_id=str(entry_id),
                value=value,
                source_mod=m.mod_id,
                priority=m.priority,
            )
    return list(merged.values())


def _collect_locale_dir_entries(
    manifests: list[ModManifest],
    subdir_names: tuple[str, ...],
    *,
    int_keys: bool,
    from_shared_optional: bool = False,
) -> dict[Any, dict[str, Any]]:
    merged: dict[Any, dict[str, Any]] = {}
    for m in manifests:
        roots: list[Path] = []
        if from_shared_optional:
            if m.locale_shared_optional_dir is not None:
                roots.append(m.locale_shared_optional_dir)
            if m.locale_exclusive_dir is not None:
                roots.append(m.locale_exclusive_dir)
        else:
            if m.locale_exclusive_dir is not None:
                roots.append(m.locale_exclusive_dir)
            # Legacy v1 fallback paths
            for legacy_rel in ("locale_patches", "custom_limbus_locale/EN"):
                lp = m.mod_dir / legacy_rel
                if lp.is_dir() and lp not in roots:
                    roots.append(lp)

        for base in roots:
            if not base.is_dir():
                continue
            for sub in subdir_names:
                folder = base / sub
                if not folder.is_dir():
                    continue
                for jp in sorted(folder.glob("*.json")):
                    raw = json.loads(jp.read_text(encoding="utf-8-sig"))
                    for rec in _iter_locale_records(raw):
                        raw_id = rec.get("id")
                        if raw_id is None:
                            continue
                        key: Any = int(raw_id) if int_keys else str(raw_id)
                        merged[key] = rec
    return merged


def collect_lang_patches(
    manifests: list[ModManifest],
    *,
    allow_shared_keywords: bool = False,
    apply_shared_locale: bool = False,
) -> tuple[LangPatchPlan, list[str]]:
    """
    Collect localization patches from selected manifests.
    - Exclusive personality tables (skill_names, personalityList, skillList, passiveList,
      battleSpeechBubbleText, illustGetConditionText, personalityVoiceDlg) apply by default.
    - Shared optional tables (bufList, keywordList, locale/shared_optional/*) ONLY apply when
      apply_shared_locale=True (minimal-invasive default is False).
    - Global unit_keywords / UnitKeyword / characterList remain strictly skipped unless
      allow_shared_keywords=True.
    """
    ordered = sorted((m for m in manifests if m.enabled), key=lambda m: (m.priority, m.mod_id))
    warnings: list[str] = []

    if allow_shared_keywords:
        unit_kw = _collect_keyed_text_rules(ordered, "unit_keywords")
    else:
        unit_kw = []
        for m in ordered:
            if m.unit_keywords:
                warnings.append(
                    f"[{m.dir_name}] 为防止污染共享阵营词条，最小侵入模式已跳过 unit_keywords ({len(m.unit_keywords)} 项)"
                )

    for m in ordered:
        for base in (m.locale_exclusive_dir, m.locale_shared_optional_dir, m.mod_dir / "locale_patches", m.mod_dir / "custom_limbus_locale"):
            if base is not None and base.is_dir():
                for bad_name in ("characterList", "UnitKeyword"):
                    if any(base.rglob(f"*{bad_name}*")):
                        warnings.append(
                            f"[{m.dir_name}] 检测到全局表目录 ({bad_name})，已按最小侵入原则忽略。"
                        )

    if apply_shared_locale:
        buf_entries = _collect_locale_dir_entries(
            ordered, ("bufList", "Bufs"), int_keys=False, from_shared_optional=True
        )
        kw_entries = _collect_locale_dir_entries(
            ordered, ("keywordList", "BattleKeywords"), int_keys=False, from_shared_optional=True
        )
    else:
        buf_entries = {}
        kw_entries = {}
        for m in ordered:
            if m.has_shared_optional_locale:
                warnings.append(
                    f"[{m.dir_name}] 最小侵入默认模式已跳过共享 Buff/阵营文案（如需改写请勾选「应用共享 Buff / 阵营文案」）。"
                )

    plan = LangPatchPlan(
        skill_names=_collect_skill_field_rules(ordered, "skill_names"),
        skill_flavors=_collect_skill_field_rules(ordered, "skill_flavors"),
        unit_keywords=unit_kw,
        personality_entries=_collect_locale_dir_entries(ordered, ("personalityList",), int_keys=True),
        skill_entries=_collect_locale_dir_entries(ordered, ("skillList",), int_keys=True),
        passive_entries=_collect_locale_dir_entries(ordered, ("passiveList",), int_keys=True),
        bubble_entries=_collect_locale_dir_entries(ordered, ("battleSpeechBubbleText", "battleSpeechBubbleDlg"), int_keys=False),
        illust_cond_entries=_collect_locale_dir_entries(ordered, ("illustGetConditionText",), int_keys=False),
        voice_dlg_entries=_collect_locale_dir_entries(ordered, ("personalityVoiceDlg",), int_keys=False),
        buf_entries=buf_entries,
        keyword_entries=kw_entries,
    )
    return plan, warnings


def _iter_skill_lang_files(lang_dir: Path) -> list[Path]:
    files: list[Path] = []
    files.extend(sorted(lang_dir.glob("Skills_personality-*.json")))
    files.extend(sorted(lang_dir.glob("Skills_Ego_Personality-*.json")))
    base = lang_dir / "Skills.json"
    if base.exists():
        files.append(base)
    return files


def _read_clean_json(path: Path, clean_backups: dict[Path, Path]) -> dict[str, Any]:
    src = clean_backups.get(path.resolve(), path)
    if not src.exists():
        src = path
    try:
        return json.loads(src.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"零协汉化 JSON 语法损坏，无法解析文件：{path.name}"
            f"（位置：第 {exc.lineno} 行第 {exc.colno} 列，错误：{exc.msg}；源文件：{src}）。"
            "请先在【环境急救箱】点击「一键重置零协汉化目录」，再用零协汉化工具重新安装纯净最新版汉化后重试！"
        ) from exc


def preflight_validate_lang_json(
    lang_dir: Path,
    plan: LangPatchPlan,
    clean_backups: dict[Path, Path] | None = None,
) -> list[str]:
    """
    Fast pre-flight JSON syntax validation for all target localization files touched by plan.
    Runs in milliseconds before any heavy AssetBundle patching begins.
    """
    if plan.total_rules <= 0 or not lang_dir.is_dir():
        return []
    bk_map = clean_backups or {}
    candidates: list[Path] = []
    if plan.skill_names or plan.skill_flavors or plan.skill_entries:
        candidates.extend(_iter_skill_lang_files(lang_dir))
    if plan.unit_keywords:
        candidates.extend(sorted(lang_dir.glob("UnitKeyword*.json")))
    if plan.personality_entries:
        candidates.append(lang_dir / "Personalities.json")
    if plan.passive_entries:
        candidates.append(lang_dir / "Passives.json")
    if plan.bubble_entries:
        candidates.append(lang_dir / "BattleSpeechBubbleDlg.json")
    if plan.illust_cond_entries:
        candidates.append(lang_dir / "Personality_Get_Condition.json")
    if plan.voice_dlg_entries:
        vdir = lang_dir / "PersonalityVoiceDlg"
        if vdir.is_dir():
            candidates.extend(sorted(vdir.glob("*.json")))
    if plan.buf_entries:
        candidates.append(lang_dir / "Bufs.json")
        candidates.extend(sorted(p for p in lang_dir.glob("Bufs-*.json") if p.name != "Bufs.json"))
    if plan.keyword_entries:
        candidates.append(lang_dir / "BattleKeywords.json")
        candidates.extend(
            sorted(p for p in lang_dir.glob("BattleKeywords-*.json") if p.name != "BattleKeywords.json")
        )

    errors: list[str] = []
    seen: set[Path] = set()
    for path in candidates:
        if not path.is_file():
            continue
        rp = path.resolve()
        if rp in seen:
            continue
        seen.add(rp)
        try:
            _read_clean_json(path, bk_map)
        except RuntimeError as exc:
            errors.append(str(exc))
    return errors


def stage_lang_patches(
    lang_dir: Path,
    plan: LangPatchPlan,
    clean_backups: dict[Path, Path],
    staging_dir: Path,
) -> tuple[dict[Path, Path], list[dict[str, Any]]]:
    """
    Build modified localization JSON files into staging_dir without touching live lang_dir.
    Returns (target_live_path -> staged_file_path, changes_list).
    """
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_outputs: dict[Path, Path] = {}
    changes: list[dict[str, Any]] = []
    in_memory_docs: dict[Path, dict[str, Any]] = {}

    def get_doc(target_path: Path) -> dict[str, Any]:
        resolved = target_path.resolve()
        if resolved not in in_memory_docs:
            in_memory_docs[resolved] = _read_clean_json(target_path, clean_backups)
        return in_memory_docs[resolved]

    dirty_paths: set[Path] = set()

    # 1. Skill names, flavors & skill_entries
    name_map = {r.skill_id: r for r in plan.skill_names}
    flavor_map = {r.skill_id: r for r in plan.skill_flavors}
    target_sids = set(name_map) | set(flavor_map) | set(plan.skill_entries)
    if target_sids:
        for path in _iter_skill_lang_files(lang_dir):
            data = get_doc(path)
            dlist = data.get("dataList", [])
            if not any(isinstance(it, dict) and it.get("id") is not None and int(it["id"]) in target_sids for it in dlist):
                continue
            modified = False
            for item in dlist:
                if not isinstance(item, dict) or item.get("id") is None:
                    continue
                sid = int(item["id"])
                if sid not in target_sids:
                    continue
                entry_spec = plan.skill_entries.get(sid)
                src_lv_map: dict[int, dict[str, Any]] = {}
                if entry_spec and isinstance(entry_spec.get("levelList"), list):
                    for slv in entry_spec["levelList"]:
                        if isinstance(slv, dict) and slv.get("level") is not None:
                            src_lv_map[int(slv["level"])] = slv
                n_rule = name_map.get(sid)
                f_rule = flavor_map.get(sid)

                for lv_obj in item.get("levelList", []):
                    if not isinstance(lv_obj, dict):
                        continue
                    lvl = int(lv_obj.get("level", 1))
                    src_lv = src_lv_map.get(lvl)
                    if src_lv is not None:
                        for fname in ("name", "desc", "abName", "flavor"):
                            if fname not in src_lv or src_lv[fname] is None:
                                continue
                            new_val = str(src_lv[fname])
                            if new_val == "" and fname not in lv_obj:
                                continue
                            if lv_obj.get(fname) != new_val:
                                lv_obj[fname] = new_val
                                modified = True
                                changes.append({"kind": f"skill_{fname}", "file": path.name, "id": sid, "level": lvl})
                        if isinstance(src_lv.get("coinlist"), list) and src_lv["coinlist"]:
                            if lv_obj.get("coinlist") != src_lv["coinlist"]:
                                lv_obj["coinlist"] = src_lv["coinlist"]
                                modified = True
                                changes.append({"kind": "skill_coinlist", "file": path.name, "id": sid, "level": lvl})
                    if n_rule is not None:
                        old_name = str(lv_obj.get("name", ""))
                        new_name = n_rule.resolve_for_level(lvl, old_name)
                        if new_name != old_name:
                            lv_obj["name"] = new_name
                            modified = True
                            changes.append({"kind": "skill_name", "file": path.name, "skill_id": sid, "new": new_name})
                    if f_rule is not None:
                        old_flavor = str(lv_obj.get("flavor") or "")
                        new_flavor = f_rule.resolve_for_level(lvl, old_flavor)
                        if new_flavor != old_flavor:
                            lv_obj["flavor"] = new_flavor
                            modified = True
                            changes.append({"kind": "skill_flavor", "file": path.name, "skill_id": sid, "new": new_flavor})
            if modified:
                dirty_paths.add(path.resolve())

    # 2. Unit keywords (only when explicitly enabled)
    if plan.unit_keywords:
        rule_map = {r.entry_id: r for r in plan.unit_keywords}
        for path in sorted(lang_dir.glob("UnitKeyword*.json")):
            data = get_doc(path)
            modified = False
            for item in data.get("dataList", []):
                eid = str(item.get("id", ""))
                rule = rule_map.get(eid)
                if rule is not None and rule.value != str(item.get("content", "")):
                    item["content"] = rule.value
                    modified = True
                    changes.append({"kind": "unit_keyword", "file": path.name, "id": eid, "new": rule.value})
            if modified:
                dirty_paths.add(path.resolve())

    # 3. Generic dataList tables
    def apply_generic(
        paths: list[Path],
        entries: dict[Any, dict[str, Any]],
        fields: tuple[str, ...],
        kind: str,
        *,
        int_keys: bool,
        sync_name_with_title: bool = False,
    ) -> None:
        if not entries:
            return
        for path in paths:
            if not path.is_file():
                continue
            data = get_doc(path)
            dlist = data.get("dataList")
            if not isinstance(dlist, list):
                continue
            modified = False
            for item in dlist:
                if not isinstance(item, dict) or item.get("id") is None:
                    continue
                try:
                    key: Any = int(item["id"]) if int_keys else str(item["id"])
                except (TypeError, ValueError):
                    continue
                src = entries.get(key)
                if src is None:
                    continue
                item_changed = False
                for fname in fields:
                    if fname not in src or src[fname] is None:
                        continue
                    new_val = str(src[fname])
                    if new_val == "" and fname not in item:
                        continue
                    if item.get(fname) != new_val:
                        item[fname] = new_val
                        item_changed = True
                if sync_name_with_title and "nameWithTitle" in item:
                    nwt = (
                        str(src["nameWithTitle"])
                        if ("nameWithTitle" in src and src["nameWithTitle"] is not None)
                        else (str(src["name"]) if ("name" in src and src["name"] is not None) else None)
                    )
                    if nwt is not None and item.get("nameWithTitle") != nwt:
                        item["nameWithTitle"] = nwt
                        item_changed = True
                if item_changed:
                    modified = True
                    changes.append({"kind": kind, "file": path.name, "id": key})
            if modified:
                dirty_paths.add(path.resolve())

    apply_generic(
        [lang_dir / "Personalities.json"],
        plan.personality_entries,
        ("title", "name", "nameWithTitle", "desc"),
        "personality",
        int_keys=True,
        sync_name_with_title=True,
    )
    apply_generic(
        [lang_dir / "Passives.json"],
        plan.passive_entries,
        ("name", "desc", "summary", "flavor"),
        "passive",
        int_keys=True,
    )
    apply_generic(
        [lang_dir / "BattleSpeechBubbleDlg.json"],
        plan.bubble_entries,
        ("desc", "dlg"),
        "battle_bubble",
        int_keys=False,
    )
    apply_generic(
        [lang_dir / "Personality_Get_Condition.json"],
        plan.illust_cond_entries,
        ("content",),
        "illust_condition",
        int_keys=False,
    )
    voice_dir = lang_dir / "PersonalityVoiceDlg"
    voice_files = sorted(voice_dir.glob("*.json")) if voice_dir.is_dir() else []
    apply_generic(
        voice_files,
        plan.voice_dlg_entries,
        ("desc", "dlg"),
        "voice_dlg",
        int_keys=False,
    )
    buf_files = [lang_dir / "Bufs.json"] + sorted(
        p for p in lang_dir.glob("Bufs-*.json") if p.name != "Bufs.json"
    )
    apply_generic(
        buf_files,
        plan.buf_entries,
        ("name", "desc", "summary"),
        "buf",
        int_keys=False,
    )
    kw_files = [lang_dir / "BattleKeywords.json"] + sorted(
        p for p in lang_dir.glob("BattleKeywords-*.json") if p.name != "BattleKeywords.json"
    )
    apply_generic(
        kw_files,
        plan.keyword_entries,
        ("name", "desc", "summary"),
        "battle_keyword",
        int_keys=False,
    )

    for idx, resolved_target in enumerate(sorted(dirty_paths)):
        staged_file = staging_dir / f"{idx:03d}_{resolved_target.name}"
        staged_file.write_text(
            json.dumps(in_memory_docs[resolved_target], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        staged_outputs[resolved_target] = staged_file

    return staged_outputs, changes
