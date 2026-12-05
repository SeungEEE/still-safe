"""Project selection and explicitly confirmed manual export tests."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .io import load,save
from .review import select_frames,export_reference,validate_manual


class ReviewTests(unittest.TestCase):
    def geometry(self):
        return dict(pinch_line_px=[[10,10],[90,10]],approach_px=[[50,80],[50,20]],
            danger_px=[[10,5],[90,5],[90,15],[10,15]],warning_px=[[10,15],[90,15],[90,30],[10,30]],
            static_regions_px=[[[2,35],[20,35],[20,60],[2,60]],[[80,35],[98,35],[98,60],[80,60]]],
            excluded_regions_px=[[[0,0],[99,0],[99,4],[0,4]]])

    def test_export_rejects_copied_draft_and_invalid_provenance(self):
        a=dict(status='copied_unconfirmed',provenance='copied_from_previous_frame',geometry=self.geometry())
        with self.assertRaisesRegex(ValueError,'confirmed'):validate_manual(a,[100,100])
        a.update(status='confirmed',provenance='automatic_tracking')
        with self.assertRaisesRegex(ValueError,'provenance'):validate_manual(a,[100,100])
        a['provenance']='user_confirmed_copy'
        validate_manual(a,[100,100])
        a['geometry']['pinch_line_px']=[[10,10],[10,10]]
        with self.assertRaisesRegex(ValueError,'distinct'):validate_manual(a,[100,100])

    def test_export_preserves_multiple_regions_and_never_uses_automatic_geometry(self):
        with TemporaryDirectory() as d:
            root=Path(d);g=self.geometry()
            project=dict(schema_version=2,kind='video_zone_review',project_id='test',videos=dict(fixed=dict(
                source_sha256='source',name='fixed.mkv',image_size=[100,100],manual_motion=dict(notes='manual',intervals=[]),
                frames=[dict(frame_index=12,reference_image_sha256='image',
                    user_annotation=dict(status='confirmed',provenance='user_manual_confirmed',geometry=g),
                    automatic=dict(geometry=dict(danger_px=[[999,999]])))])))
            save(root/'project.json',project)
            export_reference(root/'project.json','fixed',12,root/'annotation.json',root/'manual.json')
            annotation,manual=load(root/'annotation.json'),load(root/'manual.json')
            self.assertEqual(annotation['danger_px'],g['danger_px'])
            self.assertEqual(annotation['reference_frame'],12)
            self.assertEqual(manual['static_regions_px'],g['static_regions_px'])
            self.assertEqual(manual['excluded_regions_px'],g['excluded_regions_px'])

    def test_prioritizes_stop_lock_and_failure_without_all_frames(self):
        rows=[]
        for i in range(100):
            state='LOCKED' if 2<=i<20 or i>=65 else ('MOVING' if 20<=i<60 else 'SETTLING')
            rows.append(dict(frame=i,time_s=i/10,state=state,confirmations=2 if i>=65 else 1,before_fit=i<25 or i>70))
        settings=dict(intervals=[dict(start_s=0,end_s=2,state='stationary'),dict(start_s=2,end_s=6,state='moving'),dict(start_s=6,end_s=10,state='stationary')],latch=dict(settle_s=.2))
        selected=select_frames(rows,settings,10,100)
        self.assertTrue({0,2,20,60,62,65}.issubset(selected))
        self.assertLess(len(selected),15)


if __name__=='__main__':unittest.main()
