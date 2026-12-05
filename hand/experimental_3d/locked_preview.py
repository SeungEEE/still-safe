"""Saved-video comparison: original / continuous planar tracking / motor-gated latch."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np

from .io import load, save
from .latch import StructureObservation, ZoneLatch
from .manual_motion import ManualTimeline
from .offline import digest, open_video, reference_frame, validate, write_image
from .planar import PlanarTracker, polygon_mask, warp_points
from .preview import caption, tint
from .structure import StaticStructureTracker


GEOMETRY_FIELDS = ('danger_px','warning_px','pinch_line_px','approach_px')


def transform_geometry(config,h,shape):
    """Project zones, nip line A and approach direction C with one transform.

    Exclusion masks constrain tracking evidence, never these output geometries.
    """
    geometry = {key:warp_points(config[key],h) for key in GEOMETRY_FIELDS}
    for key,points in geometry.items():
        if key in ('pinch_line_px','approach_px'):
            if len(points)!=2 or np.linalg.norm(points[1]-points[0])<2:
                raise ValueError('invalid transformed line A or direction C')
        elif (len(points)<3 or not cv2.isContourConvex(points.astype(np.float32))
              or cv2.contourArea(points.astype(np.float32))<4):
            raise ValueError('invalid transformed zone polygon')
    danger,warning = [polygon_mask(shape,geometry[k]) for k in GEOMETRY_FIELDS[:2]]
    if not danger.any() or not warning.any() or (danger|warning).mean()>.85:
        raise ValueError('invalid candidate zone visibility/coverage')
    return geometry


def observe_structure(frame,config,structure,visible_regions=None):
    """Adapt the strict tracker to the existing latch, preserving failure details."""
    h,metrics = structure.estimate(frame,visible_regions=visible_regions)
    metrics = dict(metrics)
    if h is None or metrics.get('status')!='TRACKED':
        return StructureObservation(None,np.empty((0,2)),metrics)
    try:
        geometry = transform_geometry(config,h,frame.shape)
        controls = np.concatenate(list(geometry.values())
            +[warp_points(region,h) for region in structure.regions])
    except (ValueError,cv2.error) as exc:
        metrics.update(status='INVALID_GEOMETRY',reason=str(exc))
        return StructureObservation(None,np.empty((0,2)),metrics)
    return StructureObservation(h,controls,metrics)


def overlay(frame,config,h):
    view = frame.copy()
    if h is None:
        return view
    geometry = transform_geometry(config,h,frame.shape)
    dp,wp = [geometry[key] for key in ('danger_px','warning_px')]
    danger = polygon_mask(frame.shape,dp)
    warning = polygon_mask(frame.shape,wp)&~danger
    view = tint(view,danger,warning)
    for points,color in ((dp,(0,0,255)),(wp,(0,255,255))):
        cv2.polylines(view,[np.rint(np.clip(points,-10000,10000)).astype(np.int32)],True,color,1)
    a,c = [np.rint(np.clip(geometry[key],-10000,10000)).astype(np.int32)
           for key in ('pinch_line_px','approach_px')]
    cv2.line(view,tuple(a[0]),tuple(a[1]),(255,0,255),1)
    cv2.arrowedLine(view,tuple(c[0]),tuple(c[1]),(255,255,0),1,tipLength=.12)
    return view


def footer(frame,lines):
    caption(frame[max(0,frame.shape[0]-21*len(lines)-10):,:],lines)


def validate_manual_regions(config,shape):
    for group in ('static_regions_px','excluded_regions_px'):
        if not config.get(group):
            raise ValueError(f'{group} must be manually specified')
        for region in config[group]:
            points = np.asarray(region,float)
            if (points.ndim!=2 or points.shape[1]!=2 or len(points)<3
                    or not np.isfinite(points).all() or np.any(points<0)
                    or np.any(points>=shape[1::-1]) or not cv2.isContourConvex(points.astype(np.float32))):
                raise ValueError(f'invalid manual polygon in {group}')


def baseline_rows(path,source_sha256,expected,fps):
    if path is None:
        return None
    report=load(path.with_suffix('.report.json'))
    if (not report['complete'] or report['mode']!='planar'
            or report['source_sha256']!=source_sha256 or report['decoded_frames']!=expected
            or report['fps']!=fps):
        raise ValueError('baseline log must be a complete planar run of the same source')
    rows=[json.loads(s) for s in path.read_text().splitlines()]
    if len(rows)!=expected or any(r['frame']!=i or abs(r['time_s']-i/fps)>1e-6 for i,r in enumerate(rows)):
        raise ValueError('baseline log frame sequence differs from source')
    return rows


def render(video,annotation,motion,output,baseline=None):
    if output.suffix.lower()!='.mp4' or output.exists():
        raise ValueError('choose a new .mp4 output path')
    config,manual=load(annotation),load(motion)
    if digest(video)!=manual['source_sha256']:
        raise ValueError('manual motor timeline belongs to another source')
    timeline=ManualTimeline(manual)
    ref=reference_frame(video,config['reference_frame'])
    validate(config,video,ref,'planar')
    if hashlib.sha256(cv2.imencode('.png',ref)[1].tobytes()).hexdigest()!=config['reference_image_sha256']:
        raise ValueError('reference frame hash mismatch')
    validate_manual_regions(manual,ref.shape)
    structure=StaticStructureTracker(ref,manual['static_regions_px'],manual['excluded_regions_px'])
    latch=ZoneLatch(**manual['latch'])
    cap=open_video(video)
    fps,expected=cap.get(cv2.CAP_PROP_FPS),int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if not np.isfinite(fps) or fps<=0:
        cap.release();raise ValueError('invalid FPS')
    old_rows=baseline_rows(baseline,config['source_sha256'],expected,fps)
    old_tracker=None if old_rows is not None else PlanarTracker(ref,config['reference_region_px'])
    output.parent.mkdir(parents=True,exist_ok=True)
    count,writer,counts,transitions=0,None,Counter(),[]
    last_h,lock_updates,last_lock=None,0,None
    state_calls=Counter()
    try:
        with output.with_suffix('.jsonl').open('w') as log:
            while True:
                ok,frame=cap.read()
                if not ok: break
                if frame.shape!=ref.shape:raise ValueError('video image size changed')
                at=count/fps
                if old_rows is None:
                    old_h,old_metrics=old_tracker.estimate(frame)
                else:
                    row=old_rows[count]
                    old_h=np.asarray(row['homography']) if 'homography' in row else None
                    old_metrics=row
                old=overlay(frame,config,old_h)
                footer(old,['BEFORE: CONTINUOUS PLANAR / UNCALIBRATED',
                            'FRAME-BY-FRAME ZONE UPDATE' if old_h is not None else 'TRACKING FAILED / ZONES HIDDEN',
                            'NO MOTOR GATE / ROI CENTER ONLY',f'{at:.2f}s / frame {count}'])
                motor=timeline.at(at)
                detection={}
                def observe():
                    observation=observe_structure(frame,config,structure)
                    detection.update(observation.metrics)
                    return observation
                calls=latch.detections
                h=latch.update(at,motor,observe)
                if latch.detections!=calls:state_calls[motor]+=1
                view=overlay(frame,config,h)
                if h is not None:
                    if last_lock==latch.confirmations and last_h is not None and not np.array_equal(last_h,h):
                        lock_updates+=1
                    last_h,last_lock=h.copy(),latch.confirmations
                # Draw allowed masks on the raw pane, not moving zone boundaries.
                raw=frame.copy()
                for region in manual['static_regions_px']:
                    cv2.polylines(raw,[np.asarray(region,np.int32)],True,(0,255,0),1)
                footer(raw,['ORIGINAL / UNCALIBRATED','GREEN: MANUAL FIXED-STRUCTURE SEARCH AREAS',
                            'AREAS VALID ONLY AT REVIEWED NEAR-HOME VIEWS',
                            'MANUAL MOTOR STATE SIMULATION',f'{at:.2f}s motor={motor.upper()}'])
                lines=['AFTER: MOTOR-GATED LATCH / UNCALIBRATED',
                       f'{latch.state} / MANUAL MOTOR={motor.upper()}',
                       f'confirmations={latch.confirmations} vision_calls={latch.detections}',
                       'FROZEN PIXELS; NO VISION UPDATE' if h is not None else latch.reason,
                       '2D PROXY / NO HAND DEPTH OR 3D ENTRY',f'{at:.2f}s / frame {count}']
                footer(view,lines)
                if h is None:
                    cv2.rectangle(view,(2,2),(frame.shape[1]-3,frame.shape[0]-3),(0,0,255),3)
                result=np.hstack([raw,old,view])
                if writer is None:
                    writer=cv2.VideoWriter(str(output),cv2.VideoWriter_fourcc(*'mp4v'),fps,result.shape[1::-1])
                    if not writer.isOpened():raise ValueError('cannot open output encoder')
                writer.write(result)
                counts[latch.state]+=1
                state_key=(latch.state,motor,latch.confirmations)
                changed=not transitions or tuple(transitions[-1]['key'])!=state_key
                if changed:
                    transitions.append(dict(frame=count,time_s=at,key=list(state_key),reason=latch.reason))
                row=dict(frame=count,time_s=at,motor_state=motor,state=latch.state,reason=latch.reason,
                         confirmations=latch.confirmations,locked_at=latch.locked_at,
                         detector_called=bool(detection),detection=detection,
                         tracking_status=latch.metrics.get('status'),
                         stable_samples=len(latch.samples),before_fit=old_h is not None)
                if old_h is not None:
                    row['before_danger_px']=warp_points(config['danger_px'],old_h).tolist()
                if h is not None:
                    geometry=transform_geometry(config,h,frame.shape)
                    row.update(homography=h.tolist(),**{key:points.tolist() for key,points in geometry.items()})
                log.write(json.dumps(row,allow_nan=False)+'\n')
                if count%125==0 or (changed and latch.state in ('LOCKED','MOVING')):
                    write_image(output.with_name(f'{output.stem}_{count:04d}.jpg'),result)
                if changed and latch.state=='LOCKED':
                    d=structure.debug
                    if d.get('method')=='fixed_support_templates':
                        matches=np.hstack([ref.copy(),frame.copy()])
                        for a,b in zip(d['template_source'],d['template_target']):
                            pa=tuple(np.rint(a).astype(int)); pb=tuple(np.rint(b+[frame.shape[1],0]).astype(int))
                            cv2.line(matches,pa,pb,(0,255,0),1)
                            for p in (pa,pb):cv2.rectangle(matches,(p[0]-10,p[1]-10),(p[0]+10,p[1]+10),(0,255,255),1)
                    else:
                        matches=cv2.drawMatches(ref,structure.reference_keys,frame,d['current_keypoints'],d['matches'],None,
                           matchesMask=d['inliers'].astype(int).tolist() if d['inliers'] is not None else None,
                           flags=cv2.DrawMatchesFlags_NOT_DRAW_SINGLE_POINTS)
                    caption(matches,['STRICT FIXED STRUCTURES / PATCH FOOTPRINT FILTERED / UNCALIBRATED'])
                    write_image(output.with_name(f'{output.stem}_lock{latch.confirmations}_matches.jpg'),matches)
                count+=1
                if count%250==0:print(f'{video.name}: {count}/{expected}',flush=True)
    finally:
        cap.release()
        if writer is not None:writer.release()
    check=open_video(output);saved=0
    try:
        while check.read()[0]:saved+=1
    finally:check.release()
    report=dict(source_sha256=config['source_sha256'],input=str(video.resolve()),output=str(output.resolve()),
                annotation=str(annotation.resolve()),manual_motion=str(motion.resolve()),fps=fps,
                decoded_frames=count,saved_frames=saved,reported_frames=expected,states=dict(counts),
                confirmations=latch.confirmations,detector_calls=latch.detections,
                detector_calls_by_motor_state=dict(state_calls),locked_coordinate_updates=lock_updates,
                transitions=transitions,complete=count==saved==expected,
                reference_features=len(structure.reference_keys),manual_settings=manual,
                limitations=['UNCALIBRATED','Manual states are not historical motor telemetry',
                   'Fixed masks manually reviewed for near-home views only; not general hand/roller segmentation',
                   'Limited 2D similarity proxy; no camera 3D pose, nip depth or hand entry assessment',
                   'A locked zone relies on fresh correct motor state; no visual changes can move it'])
    save(output.with_suffix('.report.json'),report)
    print(json.dumps(report,indent=2))
    if not report['complete'] or lock_updates:
        raise ValueError('incomplete output or unexpected locked coordinate update')
    return report


def main():
    cv2.setNumThreads(1)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video',type=Path,required=True)
    parser.add_argument('--annotation',type=Path,required=True)
    parser.add_argument('--manual-motion',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--baseline-log',type=Path,help='optional complete previous planar log of same source')
    args=parser.parse_args()
    try:render(args.video,args.annotation,args.manual_motion,args.output,args.baseline_log)
    except (ValueError,KeyError,TypeError,OSError,cv2.error) as exc:parser.exit(1,f'locked_preview: {exc}\n')


if __name__=='__main__':main()
