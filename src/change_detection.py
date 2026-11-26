from abc import ABC, abstractmethod
from enum import StrEnum
from typing import List

import attr
import cv2
import numpy as np
from attr import define

from grid_crop import GridCrop
from utils.custom_types import BGRImageArray


class ChangeDetectorInterface(ABC):
    @abstractmethod
    def has_change(self, frame1: BGRImageArray, frame2: BGRImageArray) -> bool: ...

    def skip_frames(self) -> int:
        """Advance detector state and return a safe number of video frames to skip."""
        return 0


@define
class ChangeDetector(ChangeDetectorInterface):
    threshold: float = 7.5
    downsample_factor = 0.1
    percentile: float = 97.5
    debug: bool = False

    def has_change(self, frame1: BGRImageArray, frame2: BGRImageArray) -> bool:
        f = self.downsample_factor
        frame1_downsampled = cv2.resize(frame1, (0, 0), fx=f, fy=f)
        frame2_downsampled = cv2.resize(frame2, (0, 0), fx=f, fy=f)
        frame1_downsampled = cv2.GaussianBlur(frame1_downsampled, (5, 5), 0)
        frame2_downsampled = cv2.GaussianBlur(frame2_downsampled, (5, 5), 0)
        absdiff = cv2.absdiff(frame1_downsampled, frame2_downsampled)

        diff_score = np.percentile(np.max(absdiff, axis=2), self.percentile)

        if self.debug:
            viz = np.hstack((frame1_downsampled, frame2_downsampled, absdiff))
            viz = cv2.putText(viz, f'absdiff: {diff_score}', (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
            cv2.imshow('Change Detector', viz)
            cv2.imshow('Change Detector 2', np.hstack((frame1, frame2)))
            cv2.waitKey()

        return diff_score > self.threshold


@define
class ChangeDetectorAntiCorruption(ChangeDetectorInterface):
    segment_ys: List[int]
    segment_h: int
    icon_rows: int
    divide_each_segment: bool = False
    threshold: float = 7.5
    downsample_factor: float = 0.1
    percentile: float = 97.5
    stability_threshold: int = 0
    debug: bool = False
    _stability_counter: int = 0
    _change_list: List[bool] = attr.field(init=False)

    def has_change(self, frame1: BGRImageArray, frame2: BGRImageArray) -> bool:
        f = self.downsample_factor
        segment_h = int(self.segment_h * f)
        segment_ys = []
        for y in self.segment_ys:
            for i in range(self.icon_rows):
                base_y = int(y * f + i * segment_h)
                if self.divide_each_segment:
                    segment_ys.append(base_y)
                    segment_ys.append(base_y + segment_h // 2)
                else:
                    segment_ys.append(base_y)

        segment_h = segment_h // 2 if self.divide_each_segment else segment_h

        f1 = cv2.GaussianBlur(cv2.resize(frame1, (0, 0), fx=f, fy=f), (5, 5), 0)
        f2 = cv2.GaussianBlur(cv2.resize(frame2, (0, 0), fx=f, fy=f), (5, 5), 0)
        absdiff = cv2.absdiff(f1, f2)

        if not hasattr(self, "_change_list") or len(self._change_list) != len(segment_ys):
            self._change_list = [False] * len(segment_ys)

        diffscores = []
        for i, y_start in enumerate(segment_ys):
            y_end = y_start + segment_h
            seg = absdiff[y_start:y_end]
            if seg.size == 0:
                diffscores.append(0.0)
                continue
            score = np.percentile(np.max(seg, axis=2), self.percentile)
            diffscores.append(score)
            if score > self.threshold:
                self._change_list[i] = True

        all_changed = all(self._change_list)

        if self.debug:
            for y in segment_ys:
                cv2.putText(f1, f'{y}', (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
                cv2.line(f1, (0, y), (absdiff.shape[1], y), (255, 255, 255), 1)

            viz = np.hstack((f1, f2, absdiff))
            for i, d in enumerate(diffscores):
                color = (0, 255, 0) if self._change_list[i] else (255, 255, 255)
                cv2.putText(viz, f'{min(99, int(d))}', (30 + 30 * i, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)
            if all_changed:
                color = (0, 255, 0)
                if self._stability_counter + 1 >= self.stability_threshold:
                    color = (0, 0, 255)
                viz = cv2.copyMakeBorder(viz, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=color)
            cv2.imshow('Debug Anti Corruption Lines', f1)
            cv2.imshow('Change Detector', viz)
            cv2.waitKey()

        if all_changed:
            self._stability_counter += 1
            if self._stability_counter >= self.stability_threshold:
                self._change_list = [False] * len(segment_ys)
                self._stability_counter = 0
                return True

        return False

class ChangeDetectorSequentialState(StrEnum):
    WAITING_FOR_LAST_REEL = 'waiting_for_last_reel'
    WAITING_FOR_ARROWS = 'waiting_for_arrows'
    WAITING_FOR_STABLE_FRAME = 'waiting_for_stable_frame'
    CHANGE_DETECTED = 'change_detected'
    WAITING_FOR_REFRESH = 'waiting_for_refresh'
    COOLDOWN = 'cooldown'


# TODO: Still need final touches
@define
class ChangeDetectorSequentialFrames(ChangeDetectorInterface):
    y_midpoint = 0.5
    roi_width = 225
    roi_height = 200
    downsample_factor: float = 0.2
    stability_threshold: int = 0
    percentile: float = 97.5
    last_reel_change_threshold: int = 30
    arrow_change_threshold: int = 20
    screen_wipe_change_threshold: int = 10
    cooldown_frames: int = 50
    debug: bool = False
    _state: ChangeDetectorSequentialState = ChangeDetectorSequentialState.WAITING_FOR_REFRESH
    _frames_since_state_change: int = 0

    def skip_frames(self) -> int:
        if self._state != ChangeDetectorSequentialState.COOLDOWN:
            return 0

        frames_to_skip = max(0, self.cooldown_frames - self._frames_since_state_change)
        self._frames_since_state_change += frames_to_skip
        return frames_to_skip

    def has_change(self, frame1: BGRImageArray, frame2: BGRImageArray) -> bool:
        f = self.downsample_factor
        f1 = cv2.GaussianBlur(cv2.resize(frame1, (0, 0), fx=f, fy=f), (5, 5), 0)
        f2 = cv2.GaussianBlur(cv2.resize(frame2, (0, 0), fx=f, fy=f), (5, 5), 0)
        absdiff = cv2.absdiff(f1, f2)

        roi1_x1 = 0
        roi1_y1 = int(f1.shape[0] * self.y_midpoint - int(self.roi_height * f / 2))
        roi1_x2 = roi1_x1 + int(self.roi_width * f)
        roi1_y2 = roi1_y1 + int(self.roi_height * f)

        roi2_x1 = f1.shape[1] - int(self.roi_width * f)
        roi2_y1 = roi1_y1
        roi2_x2 = roi2_x1 + int(self.roi_width * f)
        roi2_y2 = roi1_y2

        roi_last_reel_x1 = int(f1.shape[1] * 0.66)
        roi_last_reel_y1 = int(f1.shape[0] * 0.66)
        roi_last_reel_x2 = f1.shape[1]
        roi_last_reel_y2 = f1.shape[0]

        roi1_change = np.percentile(np.max(absdiff[roi1_y1:roi1_y2, roi1_x1:roi1_x2], axis=2), self.percentile)
        roi2_change = np.percentile(np.max(absdiff[roi2_y1:roi2_y2, roi2_x1:roi2_x2], axis=2), self.percentile)
        arrow_change = np.mean([roi1_change, roi2_change])
        last_reel_change = np.percentile(np.max(absdiff[roi_last_reel_y1:roi_last_reel_y2, roi_last_reel_x1:roi_last_reel_x2], axis=2), self.percentile)
        average_change = np.mean(absdiff)

        # Run the state machine
        new_state = self._state_machine(average_change, arrow_change, last_reel_change)
        if self._state == new_state:
            self._frames_since_state_change += 1
        else:
            self._frames_since_state_change = 0
            self._state = new_state

        # Last reel fires, check arrow fires in the next N frames, then enter cooldown
        if self.debug:
            viz = f1.copy()

            viz = cv2.putText(viz, f"{self._state}", (10, 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 10)
            viz = cv2.putText(viz, f"{self._state}", (10, 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)

            viz = cv2.putText(viz, f"Average change: {int(average_change)}", (10, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 2)

            viz = cv2.rectangle(viz, (roi1_x1, roi1_y1), (roi1_x2, roi1_y2), (0, 255, 255), 2)
            viz = cv2.putText(viz, f"{int(roi1_change)}", (roi1_x1, roi1_y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 2)

            viz = cv2.rectangle(viz, (roi2_x1, roi2_y1), (roi2_x2, roi2_y2), (0, 255, 255), 2)
            viz = cv2.putText(viz, f"{int(roi2_change)}", (roi2_x1, roi2_y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 2)

            viz = cv2.rectangle(viz, (roi_last_reel_x1, roi_last_reel_y1), (roi_last_reel_x2, roi_last_reel_y2), (0, 100, 255), 2)
            viz = cv2.putText(viz, f"{int(last_reel_change)}", (roi_last_reel_x1, roi_last_reel_y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 100, 255), 2)

            combined = np.hstack([viz, f2, absdiff])
            color = (0, 100, 0) if self._state == ChangeDetectorSequentialState.CHANGE_DETECTED else (0, 0, 100)
            combined = cv2.copyMakeBorder(combined, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=color)
            cv2.imshow('debug', combined)
            cv2.waitKey()

        return self._state == ChangeDetectorSequentialState.CHANGE_DETECTED


    def _state_machine(self, average_change: int, arrow_change: int, last_reel_change: int) -> ChangeDetectorSequentialState:
        if self._state == ChangeDetectorSequentialState.WAITING_FOR_LAST_REEL:
            # Last reel fired, now we expect the arrow flash in a few frames
            if last_reel_change > self.last_reel_change_threshold:
                return ChangeDetectorSequentialState.WAITING_FOR_ARROWS

        if self._state == ChangeDetectorSequentialState.WAITING_FOR_ARROWS:
            # The arrows also fired, now we wait for a few frames to stabilize
            if arrow_change > self.arrow_change_threshold:
                if self.stability_threshold == 0:
                    return ChangeDetectorSequentialState.CHANGE_DETECTED
                return ChangeDetectorSequentialState.WAITING_FOR_STABLE_FRAME

        if self._state == ChangeDetectorSequentialState.WAITING_FOR_STABLE_FRAME:
            # Once stable we mark frame as the change frame
            if self._frames_since_state_change >= self.stability_threshold:
                return ChangeDetectorSequentialState.CHANGE_DETECTED

        if self._state == ChangeDetectorSequentialState.CHANGE_DETECTED:
            # After marking the frame, we know next frame won't come for several frames, so we enter cooldown
            return ChangeDetectorSequentialState.WAITING_FOR_REFRESH

        if self._state == ChangeDetectorSequentialState.WAITING_FOR_REFRESH:
            # Now we wait for a screen wipe
            if average_change > self.screen_wipe_change_threshold:
                return ChangeDetectorSequentialState.COOLDOWN

        if self._state == ChangeDetectorSequentialState.COOLDOWN:
            if self._frames_since_state_change >= self.cooldown_frames:
                return ChangeDetectorSequentialState.WAITING_FOR_LAST_REEL

        return self._state
