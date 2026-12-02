from collections.abc import Sequence

MIN_READABLE_BUDGET = 300


def allocate_budgets(
    sizes: Sequence[int],
    total_budget: int,
    *,
    min_stub_budget: int = MIN_READABLE_BUDGET,
) -> list[int]:
    """
    注水算法（Water-filling）预算分配：
    小文件/小表优先拿满 L0 全量，大文件/大表均分剩余预算；若余额过小则返回可用于 L3 存根的极小配额。
    """
    n = len(sizes)
    if n == 0:
        return []
    if total_budget <= 0:
        return [0] * n

    indexed = sorted(enumerate(max(0, s) for s in sizes), key=lambda item: item[1])
    allocations = [0] * n
    remaining = total_budget

    for pos, (orig_idx, size) in enumerate(indexed):
        left = n - pos
        quota = remaining // left
        if size <= quota:
            allocations[orig_idx] = size
            remaining -= size
            continue

        if quota < min_stub_budget:
            for idx_j, _ in indexed[pos:]:
                if remaining >= min_stub_budget:
                    allocations[idx_j] = min_stub_budget
                    remaining -= min_stub_budget
                else:
                    allocations[idx_j] = remaining
                    remaining = 0
            break

        base, rem = divmod(remaining, left)
        for j, (idx_j, _) in enumerate(indexed[pos:]):
            allocations[idx_j] = base + (1 if j < rem else 0)
        break

    return allocations
