import os
import csv
import argparse
import logging
import sys
import time
from datetime import timedelta
from itertools import chain, pairwise

from classification import TrainedClassifier
from fixture.predefined_extractors import extractor_map
from fixture.predefined_slots import BLAZINGHOT7, MUMMY, REELS, DRAGON, MAJESTIC, BELLS, GANGSTER, BLAZINGFRUITS, \
    MEGAREELS, DISCO, CRYSTALTREASURE, REELSDELUXE, VULCAN, ICEDFRUITS, HELLS, WORM, POSEIDON, ENERGY, MISS, HOTSEVEN, \
    BOOK


def last_exported_index(output_file, expected_header):
    with open(output_file, newline='') as csvfile:
        reader = csv.reader(csvfile)
        if next(reader, None) != expected_header:
            raise ValueError(f'Unexpected CSV header in {output_file}')
        last_index = 0
        for row in reader:
            if len(row) != len(expected_header) or int(row[0]) != last_index + 1:
                raise ValueError(f'Invalid or non-sequential row after {last_index} in {output_file}')
            last_index += 1
    return last_index


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--resume', action='store_true', help='Append after the last complete CSV row')
    parser.add_argument('--resume-video', help='Video filename containing the last exported row')
    parser.add_argument('--resume-frame', type=int, default=0,
                        help='Video frame before the last exported row, allowing overlap')
    args = parser.parse_args()
    if args.resume and not args.resume_video:
        parser.error('--resume requires --resume-video')
    if args.resume_frame < 0:
        parser.error('--resume-frame must be nonnegative')

    slots_game = BOOK
    output_file = f'{slots_game.name}.csv'
    logger = logging.getLogger('excel_export')
    logger.setLevel(logging.INFO)
    log_handler = logging.FileHandler(os.path.splitext(output_file)[0] + '.log',
                                      mode='a' if args.resume else 'w', encoding='utf-8')
    log_handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(log_handler)

    def log_uncaught_exception(exc_type, exc_value, traceback):
        logger.critical('Unhandled export exception', exc_info=(exc_type, exc_value, traceback))
        sys.__excepthook__(exc_type, exc_value, traceback)

    sys.excepthook = log_uncaught_exception
    logger.info('Started %s export, pid=%s', slots_game.name, os.getpid())

    extractor = extractor_map[slots_game.name]
    num_rows = extractor.icon_extractor.grid_crop.rows
    num_cols = extractor.icon_extractor.grid_crop.cols
    header = ['frame_index'] + [f'icon_c{c}_r{r}' for c in range(num_cols) for r in range(num_rows)]

    resume_index = last_exported_index(output_file, header) if args.resume else 0
    if args.resume:
        paths = extractor.video_paths
        if not isinstance(paths, list):
            raise ValueError(f'Video folder is unavailable: {slots_game.video_folder_path}')
        paths = sorted((path for path in paths if path.lower().endswith('.mp4')),
                       key=lambda path: os.path.basename(path).casefold())
        names = [os.path.basename(path).casefold() for path in paths]
        video_name = args.resume_video.casefold()
        if video_name not in names:
            raise ValueError(f'Resume video {args.resume_video!r} is not in {slots_game.video_folder_path}')
        extractor.video_paths = paths[names.index(video_name):]
        extractor.start_frame = args.resume_frame
        logger.info('Resuming after CSV index %s from %s, video frame %s',
                    resume_index, args.resume_video, args.resume_frame)
    extractor.recover_video_reads = True

    classifier = TrainedClassifier(slots_game.model_path, rows=extractor.icon_extractor.grid_crop.rows, cols=extractor.icon_extractor.grid_crop.cols, debug=True)

    t = time.monotonic()
    with open(output_file, mode='a' if args.resume else 'w', newline='') as csvfile:
        writer = csv.writer(csvfile)
        if not args.resume:
            writer.writerow(header)

        frame_index = resume_index + 1
        missing_icons = [-1 for _ in range(num_cols * num_rows)]
        mismatch_active = False

        def frames_with_position():
            previous_video_path = None
            for frame, index in extractor.extract_frames():
                if extractor.current_video_path != previous_video_path:
                    logger.info('First selected reel from %s at video frame %s',
                                os.path.basename(extractor.current_video_path),
                                extractor.current_video_frame)
                    previous_video_path = extractor.current_video_path
                # Capture this before pairwise fetches the following reel.
                yield (frame, index, extractor.current_video_path,
                       extractor.current_video_frame, extractor.current_video_fps,
                       extractor.current_reel_slot)

        for (frame, ocr_index, video_path, video_frame, video_fps, reel_slot), next_sample in pairwise(
                chain(frames_with_position(), [None])):
            if args.resume and ocr_index and ocr_index <= resume_index:
                continue
            if ocr_index and ocr_index != frame_index:
                next_ocr_index = next_sample[1] if next_sample else None
                if ocr_index < frame_index and next_ocr_index == ocr_index + 1:
                    action = 'trailing sequence: skip crop, hold calculated index'
                elif ocr_index > frame_index and next_ocr_index == ocr_index + 1:
                    action = 'confirmed forward gap: fill missing indices'
                else:
                    action = 'isolated mismatch: skip crop, advance one index'

                video_time = str(timedelta(seconds=round(video_frame / video_fps, 3))) if video_fps else '?'
                prefix = 'FIRST MISMATCH' if not mismatch_active else 'MISMATCH'
                message = (f'{prefix}: calculated={frame_index}, OCR={ocr_index}, next_OCR={next_ocr_index}, '
                           f'video={os.path.basename(video_path) if video_path else "?"}, '
                           f'video_frame={video_frame}, video_time={video_time}, reel_slot={reel_slot}; {action}')
                print(f"ERROR: {message}")
                logger.error(message)
                mismatch_active = True

                if ocr_index < frame_index and next_ocr_index == ocr_index + 1:
                    # A repeated/trailing sequence catches up as we discard
                    # its crops. Advancing frame_index here would keep the
                    # offset forever.
                    continue
                elif ocr_index > frame_index and next_ocr_index == ocr_index + 1:
                    # [Corruption: Entire page lost]
                    # Two consecutive OCR indices confirm a real forward gap.
                    while frame_index < ocr_index:
                        writer.writerow([frame_index] + missing_icons)
                        frame_index += 1
                else:
                    # [Corruption: Single reel is glitchy, or OCR error]
                    # An isolated bad OCR reading should not shift later rows.
                    writer.writerow([frame_index] + missing_icons)
                    frame_index += 1
                    continue
            elif ocr_index == frame_index:
                mismatch_active = False

            print("Processing frame", frame_index)
            icons = extractor.icon_extractor.extract_icons(frame)
            predictions = classifier.classify_batch(icons)
            icon_indices = [prediction[0] for prediction in predictions]

            # Convert row-major (default) to column-major
            icon_grid = [icon_indices[r * num_cols + c] for c in range(num_cols) for r in range(num_rows)]
            writer.writerow([frame_index] + icon_grid)
            frame_index += 1

    print(f"Time taken: {(time.monotonic() - t)} seconds for 1000 frames.")

    print(f"Done. Output saved to {output_file}.")
    logger.info('Completed %s export', slots_game.name)
