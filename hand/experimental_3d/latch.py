"""Motor-state-gated zone latch, independent of video and motor file I/O."""
from dataclasses import dataclass
import numpy as np


@dataclass
class StructureObservation:
    homography: np.ndarray | None
    controls_px: np.ndarray
    metrics: dict


def motion_state(sample, frame_at, max_age=.35):
    """Adapt an existing MotionHistory sample; missing/stale samples invalidate.

    A future experimental caller can poll camera_motion.json using the existing
    MotionHistory and pass its frame-aligned sample here. The saved-video caller
    must use a ManualTimeline instead, never today's file.
    """
    if (sample is None or not np.isfinite(frame_at) or not np.isfinite(sample.at)
            or not 0 <= frame_at-sample.at <= max_age):
        return 'unavailable'
    return 'stationary' if sample.stationary else 'moving'


class ZoneLatch:
    def __init__(self, settle_s=.6, stable_s=.8, min_samples=8,
                 tolerance_px=1.5, detect_interval_s=.12, max_gap_s=.5):
        values = [settle_s,stable_s,tolerance_px,detect_interval_s,max_gap_s]
        if (not np.isfinite(values).all() or min(values)<=0 or min_samples<2
                or max_gap_s<detect_interval_s):
            raise ValueError('invalid zone latch stability limits')
        self.settle_s, self.stable_s = settle_s,stable_s
        self.min_samples, self.tolerance_px = min_samples,tolerance_px
        self.detect_interval_s,self.max_gap_s = detect_interval_s,max_gap_s
        self.homography = None
        self.state = 'UNCONFIRMED'
        self.reason = 'no confirmed fixed structure'
        self.stationary_since = None
        self.last_at = None
        self.last_detect = float('-inf')
        self.samples = []
        self.confirmations = 0
        self.detections = 0
        self.metrics = {}
        self.locked_at = None

    def invalidate(self,state,reason):
        self.homography = None
        self.locked_at = None
        self.stationary_since = None
        self.samples.clear()
        self.last_detect = float('-inf')
        self.state,self.reason = state,reason
        self.metrics = {}

    def update(self,now,motor_state,observe):
        # Always consume motor state BEFORE taking the fast path for a lock.
        if not np.isfinite(now) or (self.last_at is not None and now<self.last_at):
            self.invalidate('UNCONFIRMED','invalid frame time')
            self.last_at = None
            return None
        gap = self.last_at is not None and now-self.last_at>self.max_gap_s
        self.last_at = now
        if motor_state!='stationary':
            self.invalidate('MOVING' if motor_state=='moving' else 'UNCONFIRMED',
                            'motor moving: previous zone invalidated' if motor_state=='moving'
                            else 'motor state unavailable: zone invalidated')
            return None
        if gap:
            self.invalidate('UNCONFIRMED','motor/frame sample gap')
        if self.homography is not None:
            self.state = 'LOCKED'
            self.reason = 'coordinates frozen until motor movement or unavailable state'
            return self.homography.copy()
        if self.stationary_since is None:
            self.stationary_since = now
        if now-self.stationary_since < self.settle_s-1e-9:
            self.state,self.reason = 'SETTLING','waiting after stationary motor state'
            return None
        if now-self.last_detect < self.detect_interval_s-1e-9:
            return None
        self.last_detect = now
        self.detections += 1
        observation = observe()
        if observation is None:
            self.samples.clear()
            self.metrics = {}
            self.state,self.reason = 'UNCONFIRMED','fixed structures not detected'
            return None
        self.metrics = dict(observation.metrics)
        if (observation.homography is None
                or self.metrics.get('status','TRACKED') != 'TRACKED'):
            self.samples.clear()
            self.state = 'UNCONFIRMED'
            self.reason = self.metrics.get('reason','fixed structure tracking failed')
            return None
        h = np.asarray(observation.homography,float)
        controls = np.asarray(observation.controls_px,float)
        if (h.shape!=(3,3) or not np.isfinite(h).all() or controls.ndim!=2
                or controls.shape[1]!=2 or len(controls)<4 or not np.isfinite(controls).all()):
            self.samples.clear()
            self.state,self.reason = 'UNCONFIRMED','invalid fixed structure observation'
            return None
        # Check the entire candidate window, so slow drift cannot accumulate.
        if self.samples:
            if self.samples[0][2].shape != controls.shape:
                self.samples.clear()
            else:
                positions = np.stack([s[2] for s in self.samples]+[controls])
                excursion = float(np.linalg.norm(np.ptp(positions,axis=0),axis=1).max())
                self.metrics['window_excursion_px'] = excursion
                if excursion > self.tolerance_px:
                    self.samples.clear()
        self.samples.append((now,h.copy(),controls.copy()))
        self.state,self.reason = 'CONFIRMING','continuous stable fixed structure detections required'
        span = now-self.samples[0][0]
        if len(self.samples)>=self.min_samples and span>=self.stable_s-1e-9:
            # Freeze one observed transform. No updates/vision calls while locked.
            self.homography = self.samples[-1][1].copy()
            self.locked_at = now
            self.confirmations += 1
            self.state,self.reason = 'LOCKED','stable fixed structures confirmed; coordinates frozen'
            self.samples.clear()
            return self.homography.copy()
        return None
