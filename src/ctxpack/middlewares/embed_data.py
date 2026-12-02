from pathlib import Path

from ctxpack.budget import allocate_budgets
from ctxpack.models import ContentUnit, ContextBundle, ResourceRef
from ctxpack.projectors import XlsxProjector, get_projector
from ctxpack.protocols import Middleware, RunConfig


def make_embed_data_middleware(config: RunConfig) -> Middleware:
    """[Phase 3] 汇总全部 unit 中去重后的 data 引用，按注水预算调用 FileProjector 生成附录单元。"""

    def middleware(bundle: ContextBundle) -> ContextBundle:
        if not config.embed_data:
            return bundle

        candidates: list[ResourceRef] = []
        seen_keys: set[tuple[Path, str | None]] = set()

        for unit in bundle.units:
            for res in unit.resources:
                if res.kind != "data":
                    continue
                frag_key = res.fragment if res.resolved_path.suffix.lower() == ".xlsx" else None
                key = (res.resolved_path, frag_key)
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                if not res.exists:
                    bundle.warnings.append(
                        f"找不到引用文件 '{res.raw_ref}' -> 实际查找路径：{res.resolved_path}"
                    )
                    continue
                candidates.append(res)

        if not candidates:
            return bundle

        used_appendix_chars = sum(len(u.content) for u in bundle.units if u.role != "primary")
        remaining_budget = max(0, config.budget.max_appendix_chars - used_appendix_chars)

        if config.detail == "full":
            allocations = [config.budget.max_appendix_chars] * len(candidates)
        else:
            sizes: list[int] = []
            min_demand = 1_500 if config.detail == "schema" else 0
            for res in candidates:
                try:
                    raw_size = min(res.resolved_path.stat().st_size, config.budget.max_file_scan_bytes)
                    sizes.append(max(raw_size, min_demand))
                except OSError:
                    sizes.append(min_demand)
            allocations = allocate_budgets(sizes, remaining_budget)

        projected_paths: list[str] = []
        for res, budget_chars in zip(candidates, allocations, strict=True):
            projector = get_projector(res.resolved_path)
            try:
                if isinstance(projector, XlsxProjector):
                    proj = projector.project(
                        res.resolved_path,
                        budget_chars=budget_chars,
                        detail=config.detail,
                        max_scan_bytes=config.budget.max_file_scan_bytes,
                        max_cell_chars=config.budget.max_cell_chars,
                        sheet=res.fragment or config.sheet,
                    )
                else:
                    proj = projector.project(
                        res.resolved_path,
                        budget_chars=budget_chars,
                        detail=config.detail,
                        max_scan_bytes=config.budget.max_file_scan_bytes,
                        max_cell_chars=config.budget.max_cell_chars,
                    )
            except (OSError, ValueError) as exc:
                bundle.warnings.append(
                    f"读取数据文件失败 '{res.raw_ref}' ({res.resolved_path})：{exc}"
                )
                continue

            ref_label = f"{res.raw_ref}#{res.fragment}" if res.fragment else res.raw_ref
            name_label = f"{res.resolved_path.name}#{res.fragment}" if res.fragment else res.resolved_path.name
            is_dir_mode = bundle.metadata.get("adapter") == "directory"
            unit_title = ref_label if is_dir_mode else f"{name_label}（引用：{ref_label}）"
            bundle.units.append(
                ContentUnit(
                    title=unit_title,
                    content=proj.body,
                    role="data_appendix",
                    format="code",
                    source_path=res.resolved_path,
                    code_lang=proj.code_lang,
                    summary_note=proj.summary_note,
                    fidelity=proj.fidelity,
                    relative_path=res.raw_ref,
                )
            )
            projected_paths.append(str(res.resolved_path))

        if projected_paths:
            bundle.metadata["projected_data"] = projected_paths

        return bundle

    return middleware
