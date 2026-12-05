"""Audit feature centers, descriptor footprints and used matches on saved frames."""
import argparse
from pathlib import Path

import cv2
import numpy as np

from .io import load,save
from .offline import digest,reference_frame,write_image
from .planar import PlanarTracker,polygon_mask
from .preview import caption
from .structure import StaticStructureTracker


def audit(video,annotation,manual,folder,seconds):
    config,settings=load(annotation),load(manual)
    if digest(video)!=config['source_sha256'] or config['source_sha256']!=settings['source_sha256']:
        raise ValueError('source annotation/timeline hash mismatch')
    folder.mkdir(parents=True,exist_ok=True)
    ref=reference_frame(video,config['reference_frame'])
    old=PlanarTracker(ref,config['reference_region_px'])
    strict=StaticStructureTracker(ref,settings['static_regions_px'],settings['excluded_regions_px'])
    roller=polygon_mask(ref.shape,settings['excluded_regions_px'][0])
    roi=polygon_mask(ref.shape,config['reference_region_px'])
    clearance=cv2.distanceTransform(np.pad(roi.astype(np.uint8)*255,1),cv2.DIST_L2,cv2.DIST_MASK_PRECISE)[1:-1,1:-1]
    def risk(key):
        x,y=map(lambda v:int(round(v)),key.pt)
        radius=int(np.ceil(np.sqrt(2)*key.size/2))
        low=max(0,y-radius);high=min(ref.shape[0],y+radius+1)
        left=max(0,x-radius);right=min(ref.shape[1],x+radius+1)
        return bool(roller[low:high,left:right].any())
    info=dict(source_sha256=config['source_sha256'],reference_features=len(old.keys),
              reference_centers_in_conservative_roller_exclusion=sum(bool(roller[int(round(k.pt[1])),int(round(k.pt[0]))]) for k in old.keys),
              reference_footprints_touch_conservative_roller_exclusion=sum(risk(k) for k in old.keys),
              reference_footprints_cross_roi_top=int(sum(k.pt[1]-k.size/2*np.sqrt(2)<110 for k in old.keys)),
              reference_footprints_outside_roi=int(sum(clearance[int(round(k.pt[1])),int(round(k.pt[0]))]<k.size/2*np.sqrt(2) for k in old.keys)),
              strict_reference_features=len(strict.reference_keys),frames=[],
              caveat='Top exclusion is a manually conservative roller envelope, not ground truth segmentation. Keypoint center, descriptor support and accepted inlier are different. Potential footprint contamination does not prove all jitter is caused by rotation.')
    original=ref.copy()
    for key in old.keys:
        color=(0,0,255) if risk(key) else (0,255,255)
        p=tuple(int(round(v)) for v in key.pt)
        cv2.circle(original,p,int(np.ceil(np.sqrt(2)*key.size/2)),color,1)
        cv2.circle(original,p,1,(255,255,255),-1)
    caption(original,['BEFORE: CENTERS WHITE / PATCH DIAGONALS',
                      'RED: SUPPORT TOUCHES CONSERVATIVE ROLLER MASK', 'UNCALIBRATED'])
    clean=cv2.drawKeypoints(ref,strict.reference_keys,None,color=(0,255,0),flags=cv2.DRAW_MATCHES_FLAGS_DRAW_RICH_KEYPOINTS)
    for region in settings['static_regions_px']:
        cv2.polylines(clean,[np.asarray(region,np.int32)],True,(0,255,0),1)
    caption(clean,['AFTER: FIXED SUPPORT / FULL PATCH INSIDE MASK',
                   f'{len(strict.reference_keys)} accepted reference features','UNCALIBRATED'])
    write_image(folder/f'{video.stem}_feature_support_audit.jpg',np.hstack([original,clean]))
    cap=cv2.VideoCapture(str(video));fps=cap.get(cv2.CAP_PROP_FPS);cap.release()
    for seconds_at in seconds:
        index=round(seconds_at*fps)
        frame=reference_frame(video,index)
        h,metrics=old.estimate(frame)
        d=old.debug;keep=d['inliers'];matches=d['matches']
        used=[m for i,m in enumerate(matches) if keep is not None and keep[i]]
        current=d['current_keypoints']
        # This conservative mask is meaningful only in near-home views.
        row=dict(frame=index,time_s=seconds_at,old_fit=h is not None,metrics=metrics,
                 current_candidates=len(current),
                 current_candidates_in_top_exclusion=sum(bool(roller[int(round(k.pt[1])),int(round(k.pt[0]))]) for k in current),
                 fitted_inliers=len(used),
                 inlier_current_footprints_touch_top_exclusion=sum(risk(current[m.trainIdx]) for m in used),
                 inlier_current_centers_in_top_exclusion=sum(bool(roller[int(round(current[m.trainIdx].pt[1])),int(round(current[m.trainIdx].pt[0]))]) for m in used))
        info['frames'].append(row)
        matched=cv2.drawMatches(ref,old.keys,frame,current,matches,None,
              matchesMask=keep.astype(int).tolist() if keep is not None else None,
              flags=cv2.DrawMatchesFlags_NOT_DRAW_SINGLE_POINTS)
        caption(matched,[f'BEFORE MATCH AUDIT {seconds_at:.2f}s / UNCALIBRATED',
                         'LEFT: REFERENCE / RIGHT: CURRENT / LINES: FIT INLIERS WHEN AVAILABLE'])
        write_image(folder/f'{video.stem}_audit_matches_{index:04d}.jpg',matched)
    save(folder/f'{video.stem}_feature_audit.json',info)
    print(info)
    return info


def main():
    cv2.setNumThreads(1)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video',type=Path,required=True)
    parser.add_argument('--annotation',type=Path,required=True)
    parser.add_argument('--manual-motion',type=Path,required=True)
    parser.add_argument('--out-dir',type=Path,required=True)
    parser.add_argument('--seconds',type=float,nargs='+',default=[0,5,10,20,30])
    a=parser.parse_args()
    try:audit(a.video,a.annotation,a.manual_motion,a.out_dir,a.seconds)
    except (ValueError,OSError,KeyError,cv2.error) as e:parser.exit(1,f'diagnose: {e}\n')


if __name__=='__main__':main()
