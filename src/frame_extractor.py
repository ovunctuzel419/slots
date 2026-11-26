import os
import time
from typing import Optional, Generator, Union, List, Tuple

import cv2
from attr import define

from change_detection import ChangeDetector, ChangeDetectorInterface
from icon_extractor import IconExtractor
from template_ocr import read_frame_index
from utils.custom_types import BGRImageArray
from subframe_finder import SubframeFinder


@define
class FrameExtractor:
    """ Extracts frames from a video (ignoring static frames), and splits grid components. """
    video_paths: Union[str, List[str]]
    subframe_finder: SubframeFinder
    icon_extractor: IconExtractor
    change_detector: ChangeDetectorInterface = ChangeDetector()
    start_frame: int = 0
    start_frame_only_affects_first_video: bool = True
    ocr_digit_height: int = 64
    _last_frame: Optional[BGRImageArray] = None
    current_video_path: Optional[str] = None
    current_video_frame: Optional[int] = None
    current_video_fps: Optional[float] = None
    current_reel_slot: Optional[int] = None
    recover_video_reads: bool = False

    def extract_frames(self) -> Generator[Tuple[BGRImageArray, int], None, None]:
        video_paths = self.video_paths if isinstance(self.video_paths, list) else [self.video_paths]
        video_paths = [vp for vp in video_paths if os.path.splitext(vp)[-1] == '.mp4']
        video_paths = sorted(video_paths, key=lambda path: os.path.basename(path).casefold())
        print("Processing", len(video_paths), "videos: ", str([str(p) + '\n' for p in video_paths]))

        for video_index, video_path in enumerate(video_paths):
            for attempt in range(6):
                cap = cv2.VideoCapture(video_path)
                if cap.isOpened():
                    break
                cap.release()
                if attempt == 5:
                    raise FileNotFoundError(f'Could not open {video_path} after 6 attempts')
                print(f'Could not open {video_path}; retrying in 5 seconds', flush=True)
                time.sleep(5)

            if video_index == 0 or not self.start_frame_only_affects_first_video:
                cap.set(cv2.CAP_PROP_POS_FRAMES, self.start_frame)

            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            while cap.isOpened():
                frame = self._get_next_frame_with_change(cap)
                if frame is None:
                    video_frame = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
                    if total_frames and video_frame < total_frames - 120:
                        if not self.recover_video_reads:
                            cap.release()
                            raise OSError(f'Video read stopped early: {video_path}, '
                                          f'frame {video_frame} of {total_frames}')
                        cap.release()
                        cap, frame = self._recover_video_read(video_path, video_frame, total_frames)
                        self._last_frame = frame
                    else:
                        break
                self.current_video_path = video_path
                self.current_video_frame = int(cap.get(cv2.CAP_PROP_POS_FRAMES)) - 1
                self.current_video_fps = cap.get(cv2.CAP_PROP_FPS)

                # Optionally, extract the frame index from the video
                frame_index_crops = self.subframe_finder.grid_crop.crop(frame)
                indices = [read_frame_index(crop[-self.ocr_digit_height:, :]) for crop in frame_index_crops]

                subframes = self.subframe_finder.find_subframes(frame, video_filename=os.path.basename(video_path))

                os.makedirs('ocr_debug', exist_ok=True)
                video_name = os.path.splitext(os.path.basename(video_path))[0]
                for i, crop in enumerate(frame_index_crops):
                    debug_path = os.path.join('ocr_debug', f'{video_name}_{os.getpid()}_ocr{i}.jpeg')
                    cv2.imwrite(debug_path, crop[-self.ocr_digit_height:, :])

                for slot, (subframe, index) in enumerate(zip(subframes, indices), start=1):
                    self.current_reel_slot = slot
                    yield subframe, index
            cap.release()

    @staticmethod
    def _recover_video_read(video_path: str, failed_frame: int, total_frames: int):
        # Reopen first: a cloud-backed file may have failed transiently. If the
        # encoded frame is damaged, seek to later keyframes within 20 seconds.
        attempts = (0, 0, 120, 300, 600, 1200)
        for offset in attempts:
            candidate = failed_frame + offset
            if candidate >= total_frames - 120:
                break
            cap = cv2.VideoCapture(video_path)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_POS_FRAMES, candidate)
                ret, frame = cap.read()
                if ret:
                    actual_frame = int(cap.get(cv2.CAP_PROP_POS_FRAMES)) - 1
                    print(f'Recovered video read at {video_path}, frame {actual_frame} '
                          f'(failure at {failed_frame})', flush=True)
                    return cap, frame
            cap.release()
            if offset == 0:
                time.sleep(2)
        raise OSError(f'Video read stopped early and recovery failed: {video_path}, '
                      f'frame {failed_frame} of {total_frames}')

    def extract_icons(self) -> Generator[BGRImageArray, None, None]:
        for frame in self.extract_frames():
            icons = self.icon_extractor.extract_icons(frame)
            for icon in icons:
                yield icon

    def _get_next_frame_with_change(self, cap: cv2.VideoCapture) -> Optional[BGRImageArray]:
        has_change = False

        while cap.isOpened():
            frames_to_skip = self.change_detector.skip_frames()
            if frames_to_skip:
                for _ in range(frames_to_skip):
                    if not cap.grab():
                        return None
                ret, frame = cap.retrieve()
                if not ret:
                    return None
                self._last_frame = frame
                continue

            ret, frame = cap.read()

            if not ret:
                break

            # The first frame is always provided
            if self._last_frame is None:
                self._last_frame = frame
                return frame

            if self._last_frame is not None:
                if self.change_detector.has_change(frame, self._last_frame):
                    has_change = True
                elif has_change:
                    self._last_frame = frame
                    return frame
            self._last_frame = frame
        return None

