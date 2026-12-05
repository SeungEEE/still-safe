"""Explicit manual motor-state simulation for old recordings; no motor-file I/O."""
import numpy as np


class ManualTimeline:
    def __init__(self,config):
        if (config.get('schema_version')!=1
                or config.get('provenance')!='manual_video_intervals'):
            raise ValueError('manual timeline provenance required')
        self.intervals = config['intervals']
        end = 0.
        for interval in self.intervals:
            a,b = interval['start_s'],interval['end_s']
            if (not np.isfinite([a,b]).all() or a<end or a<0 or b<=a
                    or interval['state'] not in ('moving','stationary','unavailable')):
                raise ValueError('invalid/overlapping manual motion intervals')
            end = b

    def at(self,seconds):
        for interval in self.intervals:
            if interval['start_s']<=seconds<interval['end_s']:
                return interval['state']
        return 'unavailable'
