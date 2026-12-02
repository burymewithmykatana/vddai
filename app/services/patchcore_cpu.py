"""Establish the sealed CPU execution profile once at process startup."""

import torch
from threadpoolctl import threadpool_info, threadpool_limits

from app.services.model_package_loader import ModelPackageCompatibilityError
from ml.patchcore import CPU_THREADS, INTEROP_THREADS


def initialize_patchcore_profile() -> bool:
    """Baseline inference remains available if the process cannot support PatchCore."""
    try:
        if torch.get_num_interop_threads() != INTEROP_THREADS:
            torch.set_num_interop_threads(INTEROP_THREADS)
        torch.set_num_threads(CPU_THREADS)
        threadpool_limits(limits=CPU_THREADS, user_api="blas")
        require_patchcore_profile()
    except (RuntimeError, ValueError, OSError):
        return False
    return True


def require_patchcore_profile() -> None:
    pools = [pool for pool in threadpool_info() if pool["user_api"] == "blas"]
    if (
        torch.get_num_threads() != CPU_THREADS
        or torch.get_num_interop_threads() != INTEROP_THREADS
        or not pools
        or any(pool["num_threads"] != CPU_THREADS for pool in pools)
    ):
        raise ModelPackageCompatibilityError(
            "PatchCore CPU execution profile is unavailable."
        )
