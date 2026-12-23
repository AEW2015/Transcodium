"""Run both host boost comparisons using the common measured pilot settings."""
from simulate import inspect
if __name__=="__main__":
    import concurrent.futures as ft
    with ft.ThreadPoolExecutor(2)as pool:
        for result in pool.map(inspect,[(i,k,60)for i in ("01","02")for k in ("b","d")]):
            assert result["stats"]["rolling_peak"]<=98000
