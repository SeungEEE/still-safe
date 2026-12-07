"""Disk-backed calibration histograms for the MCT 2.5.1 IMX exporter."""

import pickle
from contextlib import ExitStack, contextmanager
from importlib.metadata import version
from tempfile import TemporaryFile
from unittest.mock import patch

import numpy as np


class _HistogramFile:
    """Append native (counts, edges) records, then replay them in batch order."""

    def __init__(self, stream):
        self.stream = stream
        self.records = 0
        self.low = np.inf
        self.high = -np.inf

    def append(self, histogram):
        counts, edges = histogram
        self.low = min(self.low, edges[0])
        self.high = max(self.high, edges[-1])
        pickle.dump((counts, edges), self.stream, protocol=pickle.HIGHEST_PROTOCOL)
        self.records += 1

    def finish(self, collector):
        from model_compression_toolkit.core.common.collectors.histogram_collector import interpolate_histogram

        if self.records:
            edges = np.linspace(self.low, self.high, collector._n_bins + 1)
            self.stream.seek(0)
            # Same edges, interpolation and addition order as MCT's _merge_histograms.
            counts, batch_edges = pickle.load(self.stream)
            merged = interpolate_histogram(edges, batch_edges, counts)
            for _ in range(1, self.records):
                counts, batch_edges = pickle.load(self.stream)
                merged += interpolate_histogram(edges, batch_edges, counts)
            collector._counts = merged
            collector._bins = edges
        collector._histogram_per_iteration = []
        self.stream.close()


@contextmanager
def disk_backed_calibration(directory):
    """Scope the MCT integration to one standalone export process."""
    if version("model-compression-toolkit") != "2.5.1":
        raise RuntimeError("Disk-backed IMX calibration requires model-compression-toolkit==2.5.1.")

    from model_compression_toolkit.core import runner
    from model_compression_toolkit.core.common.collectors.statistics_collector import StatsCollector

    prepare = runner.quantization_preparation_runner

    def prepare_on_disk(graph, representative_data_gen, **kwargs):
        first_pass = True

        def batches():
            nonlocal first_pass
            if not first_pass:
                yield from representative_data_gen()
                return
            first_pass = False
            # MCT has attached collectors before requesting the first calibration batch.
            with ExitStack() as files:
                histories = {}
                for outputs in graph.node_to_out_stats_collector.values():
                    stats_list = outputs if isinstance(outputs, (tuple, list)) else (outputs,)
                    for stats in stats_list:
                        if not isinstance(stats, StatsCollector):
                            continue
                        for collector in (stats.hc, stats.weighted_hc):
                            if collector in histories:
                                continue
                            stream = files.enter_context(TemporaryFile(dir=directory))
                            history = _HistogramFile(stream)
                            histories[collector] = history
                            collector._histogram_per_iteration = history
                print(f"Spooling calibration histograms to temporary files in {directory}", flush=True)
                yield from representative_data_gen()
                for collector, history in histories.items():
                    history.finish(collector)

        return prepare(graph=graph, representative_data_gen=batches, **kwargs)

    with patch.object(runner, "quantization_preparation_runner", prepare_on_disk):
        yield
