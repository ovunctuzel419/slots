from typing import Optional

import cv2
import os
import numpy as np

from utils.paths import resource_path


templates = {}
path = os.path.join(resource_path('digits'))

for i in range(10):
    img = cv2.imread(f'{path}/{i}.png', cv2.IMREAD_GRAYSCALE)
    templates[i] = img


def read_frame_index(cropped_image: np.ndarray, debug: bool = False) -> Optional[int]:
    # The index occupies the center of the full video strip. Keep tight crops
    # intact so callers can still pass an image containing just the digits.
    if cropped_image.shape[1] >= 300:
        width = cropped_image.shape[1]
        cropped_image = cropped_image[:, width // 4:width * 3 // 4]

    gray = cv2.cvtColor(cropped_image, cv2.COLOR_BGR2GRAY)
    gray = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)

    # A strong template score alone can match the bright frame border. Require
    # enough vertical and horizontal foreground inside each matched patch.
    otsu_threshold, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    _, bright = cv2.threshold(gray, max(120, otsu_threshold), 255, cv2.THRESH_BINARY)

    def has_digit_foreground(x: int, y: int, w: int, h: int) -> bool:
        patch = bright[y:y + h, x:x + w]
        rows = np.count_nonzero(np.count_nonzero(patch, axis=1) >= max(2, int(w * 0.12)))
        cols = np.count_nonzero(np.count_nonzero(patch, axis=0) >= max(2, int(h * 0.12)))
        area = cv2.countNonZero(patch)
        return rows >= h * 0.5 and cols >= w * 0.35 and area >= w * h * 0.1

    all_detections = []
    threshold = 0.75
    for digit, temp in templates.items():
        w, h = temp.shape[::-1]
        response = cv2.matchTemplate(gray, temp, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(response >= threshold)
        for y, x in zip(ys, xs):
            x, y = int(x), int(y)
            if not has_digit_foreground(x, y, w, h):
                continue
            all_detections.append({
                'x1': x,
                'x2': x + w,
                'y1': y,
                'y2': y + h,
                'score': float(response[y, x]),
                'digit': str(digit)
            })

    all_detections.sort(key=lambda det: det['score'], reverse=True)
    final_hits = []
    used_pixels = np.zeros(gray.shape[1], dtype=bool)
    for det in all_detections:
        center_x = (det['x1'] + det['x2']) // 2
        if not used_pixels[center_x]:
            final_hits.append(det)
            used_pixels[det['x1']:det['x2']] = True

    final_hits.sort(key=lambda det: det['x1'])
    result = ''.join(det['digit'] for det in final_hits)

    if debug:
        view = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        for det in final_hits:
            cv2.rectangle(view, (det['x1'], det['y1']), (det['x2'] - 1, det['y2'] - 1), (0, 255, 0), 2)
            cv2.putText(view, det['digit'], (det['x1'], max(12, det['y1'] - 3)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1, cv2.LINE_AA)

        canvas = np.zeros((128, 1200, 3), dtype=np.uint8)
        scale = min(canvas.shape[1] / view.shape[1], canvas.shape[0] / view.shape[0])
        scaled = cv2.resize(view, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        x = (canvas.shape[1] - scaled.shape[1]) // 2
        y = (canvas.shape[0] - scaled.shape[0]) // 2
        canvas[y:y + scaled.shape[0], x:x + scaled.shape[1]] = scaled
        header = np.zeros((52, 1200, 3), dtype=np.uint8)
        scores = '  '.join(f'{det["digit"]}: {det["score"]:.2f}' for det in final_hits)
        cv2.putText(header, f'OCR: {result or "<no matches>"}', (12, 38),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 2, cv2.LINE_AA)
        cv2.putText(header, scores, (300, 35),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 0), 1, cv2.LINE_AA)
        visualization = np.vstack((header, canvas))
        window = 'OCR final detections'
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        cv2.imshow(window, visualization)
        cv2.resizeWindow(window, 1200, 180)
        cv2.waitKey(0)
        cv2.destroyWindow(window)

    try:
        return int(result)
    except ValueError:
        return None
