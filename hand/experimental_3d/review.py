"""Build one offline review editor and export confirmed manual reference frames."""
import argparse
import base64
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np

from .io import HERE,load,save
from .manual_motion import ManualTimeline
from .offline import digest,open_video
from .planar import warp_points

FIELDS=('pinch_line_px','approach_px','static_regions_px','excluded_regions_px','danger_px','warning_px')
MULTI=('static_regions_px','excluded_regions_px')


def select_frames(rows,settings,fps,total):
    selected={0:['시작 기준 장면']}
    def add(index,reason):
        index=max(0,min(total-1,int(index)))
        selected.setdefault(index,[])
        if reason not in selected[index]:selected[index].append(reason)
    for row in rows:
        if row['state']=='LOCKED' and (row['frame']==0 or rows[row['frame']-1]['state']!='LOCKED'):
            add(row['frame'],'최초 확정' if row['confirmations']==1 else '이동 종료 후 재확정 · 위치 검증 우선')
    for interval in settings['intervals']:
        start=interval['start_s']
        if interval['state']=='moving':add(round(start*fps),'수동 이동 시작 · 구역 무효화')
        elif interval['state']=='stationary' and start>0:
            add(round(start*fps),'각도 변경 후 정지 · 기준 영역 지정 우선')
            add(round((start+settings['latch']['settle_s'])*fps),'진동 대기 후 재검출 시작')
    # Select at most one example of each failure, separated from transition frames.
    for start,end,reason in [(2,total/fps,'연속 추적 실패 · 기준점 검토'),
                              (37,total/fps,'이동 후 연속 추적 실패')]:
        candidates=[r['frame'] for r in rows if start<=r['time_s']<end and not r['before_fit']
                    and all(abs(r['frame']-n)>=round(fps*1.5) for n in selected)]
        if candidates:add(candidates[0],reason)
    # A hand-approach example and a large-view-change example, without requesting all frames.
    add(round(20*fps),'손 접근·고정 유지 확인' if total<1000 else '큰 시점 변화 · 추적 실패 예시')
    add(min(total-1,round(50*fps)),'마지막 정지 장면 · 유지 확인')
    return selected


def data_image(frame,quality=92):
    ok,buffer=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,quality])
    if not ok:raise ValueError('cannot encode review image')
    return 'data:image/jpeg;base64,'+base64.b64encode(buffer).decode('ascii')


def build(output,artifacts):
    project=dict(schema_version=2,kind='video_zone_review',provenance='UNCALIBRATED',
        notes='User annotations are manual validation/calibration references. Automatic overlays are separate, never confirmation. Copied coordinates require user confirmation. No service integration.',videos={})
    fingerprints=[]
    for name in ('fixed','moving'):
        report=load(artifacts/f'{name}_latched_v2.report.json')
        if not report['complete']:raise ValueError('complete latch comparison required')
        source=Path(report['input'])
        config,settings=load(HERE/f'saved_{name}.json'),load(HERE/f'manual_{name}.json')
        source_hash=digest(source)
        if source_hash!=report['source_sha256'] or source_hash!=config['source_sha256']:
            raise ValueError('review source changed')
        rows=[json.loads(s) for s in (artifacts/f'{name}_latched_v2.jsonl').read_text().splitlines()]
        if len(rows)!=report['decoded_frames']:raise ValueError('incomplete frame log')
        chosen=select_frames(rows,settings,report['fps'],report['decoded_frames'])
        frames=[];cap=open_video(source);index=0
        try:
            while True:
                ok,frame=cap.read()
                if not ok:break
                if index in chosen:
                    row=rows[index]
                    geometry={key:[] for key in FIELDS}
                    if index==config['reference_frame']:
                        for key in ('pinch_line_px','approach_px','danger_px','warning_px'):geometry[key]=config[key]
                        geometry['static_regions_px']=settings['static_regions_px']
                        geometry['excluded_regions_px']=settings['excluded_regions_px']
                    automatic=None
                    if 'homography' in row:
                        h=np.asarray(row['homography'])
                        auto={key:[] for key in FIELDS}
                        for key in ('pinch_line_px','approach_px','danger_px','warning_px'):auto[key]=warp_points(config[key],h).tolist()
                        auto['static_regions_px']=[warp_points(r,h).tolist() for r in settings['static_regions_px']]
                        automatic=dict(engine='motor_gated_latch_2d_proxy',state=row['state'],geometry=auto,
                                       confirmations=row['confirmations'],locked_at=row['locked_at'],provenance='automatic_tracking')
                    frames.append(dict(frame_index=index,time_s=index/report['fps'],reasons=chosen[index],
                        image=data_image(frame),thumbnail=data_image(cv2.resize(frame,(192,144)),80),
                        reference_image_sha256=hashlib.sha256(cv2.imencode('.png',frame)[1].tobytes()).hexdigest(),
                        user_annotation=dict(geometry=geometry,status='draft',
                            provenance='initial_suggestion' if index==config['reference_frame'] else 'unannotated',
                            notes='이전 실험의 임시 픽셀 초안입니다. A/C 확인과 별개로 구역 폭·구조물 영역을 대조한 후 작성 완료하세요.' if index==config['reference_frame'] else '',
                            confirmed_at=None,updated_at='',copied_from=None),
                        automatic=automatic,experiment_state=row['state'],manual_motor_state=row['motor_state']))
                index+=1
        finally:cap.release()
        project['videos'][name]=dict(name=source.name,source_sha256=source_hash,fps=report['fps'],
            frame_count=report['decoded_frames'],image_size=config['image_size'],manual_motion=settings,frames=frames)
        fingerprints.append(source_hash+':'+','.join(str(f['frame_index']) for f in frames))
    project['project_id']=hashlib.sha256('|'.join(fingerprints).encode()).hexdigest()[:20]
    output.parent.mkdir(parents=True,exist_ok=True)
    encoded=json.dumps(project,ensure_ascii=False,allow_nan=False).replace('<','\\u003c')
    output.write_text((HERE/'review.html').read_text().replace('__PAYLOAD__',encoded),encoding='utf-8')
    save(output.with_suffix('.json'),project)
    print(f'wrote {output} and {output.with_suffix(".json")}')
    print({name:[f['frame_index'] for f in v['frames']] for name,v in project['videos'].items()})
    return project


def validate_manual(annotation,size):
    if annotation.get('status')!='confirmed':raise ValueError('only explicitly user-confirmed frames can be exported')
    if annotation.get('provenance') not in ('user_manual_confirmed','user_confirmed_copy'):
        raise ValueError('confirmed manual provenance required')
    g=annotation['geometry']
    for key in FIELDS:
        groups=g[key] if key in MULTI else [g[key]]
        if key in MULTI and len(groups)<(2 if key=='static_regions_px' else 1):raise ValueError('fixed/exclusion regions missing')
        for points in groups:
            p=np.asarray(points,float)
            if (p.ndim!=2 or p.shape[1]!=2 or not np.isfinite(p).all() or np.any(p<0) or np.any(p>=size)):
                raise ValueError(f'invalid {key} coordinates')
            if key in ('pinch_line_px','approach_px'):
                if len(p)!=2 or np.linalg.norm(p[0]-p[1])<2:raise ValueError('two distinct line points required')
            elif len(p)<3 or not cv2.isContourConvex(p.astype(np.float32)) or cv2.contourArea(p.astype(np.float32))<2:
                raise ValueError('convex region polygons required')
    return g


def export_reference(project_path,video_id,index,annotation_output,motion_output):
    project=load(project_path)
    if project.get('schema_version')!=2 or project.get('kind')!='video_zone_review':raise ValueError('not a review project')
    video=project['videos'][video_id]
    frame=next((f for f in video['frames'] if f['frame_index']==index),None)
    if frame is None:raise ValueError('frame not in review project')
    g=validate_manual(frame['user_annotation'],video['image_size'])
    if annotation_output.exists() or motion_output.exists():raise ValueError('choose new export paths')
    config=dict(schema_version=1,provenance='temporary_visual_alignment',source_sha256=video['source_sha256'],
        source_name=video['name'],reference_frame=index,image_size=video['image_size'],
        reference_image_sha256=frame['reference_image_sha256'],geometry_confirmation='USER MANUAL REFERENCE / UNCALIBRATED',
        **{key:g[key] for key in ('pinch_line_px','approach_px','danger_px','warning_px')},
        reference_region_px=g['static_regions_px'][0],
        notes='Exported user reference for isolated experiment, not a calibrated 3D model. Multiple structure regions are in companion manual timeline.',
        user_reference=dict(project_id=project['project_id'],annotation=frame['user_annotation']))
    manual=video['manual_motion']
    manual['static_regions_px']=g['static_regions_px'];manual['excluded_regions_px']=g['excluded_regions_px']
    manual['reference_frame']=index
    manual['notes']+=' User-confirmed regions exported from integrated editor; valid only for matching reviewed views.'
    annotation_output.parent.mkdir(parents=True,exist_ok=True);motion_output.parent.mkdir(parents=True,exist_ok=True)
    save(annotation_output,config);save(motion_output,manual)
    print('exported confirmed reference; no service settings changed')


def main():
    cv2.setNumThreads(1)
    p=argparse.ArgumentParser(description=__doc__);subs=p.add_subparsers(dest='command',required=True)
    s=subs.add_parser('build');s.add_argument('--output',type=Path,default=HERE/'artifacts/review.html')
    s.add_argument('--artifacts-dir',type=Path,default=HERE/'artifacts/locked')
    s=subs.add_parser('export-reference');s.add_argument('--project',type=Path,required=True)
    s.add_argument('--video',choices=['fixed','moving'],required=True);s.add_argument('--frame',type=int,required=True)
    s.add_argument('--annotation-output',type=Path,required=True);s.add_argument('--manual-motion-output',type=Path,required=True)
    a=p.parse_args()
    try:
        if a.command=='build':build(a.output,a.artifacts_dir)
        else:export_reference(a.project,a.video,a.frame,a.annotation_output,a.manual_motion_output)
    except (OSError,ValueError,KeyError,TypeError,cv2.error) as e:p.exit(1,f'review: {e}\n')


if __name__=='__main__':main()
