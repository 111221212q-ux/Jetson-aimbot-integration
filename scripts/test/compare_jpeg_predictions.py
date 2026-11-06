"""Compare same-frame decoder replays; this is not a labeled accuracy test."""
import argparse
import json
from pathlib import Path


def iou(a, b):
    width = max(0, min(a['cx']+a['w']/2, b['cx']+b['w']/2)-max(a['cx']-a['w']/2, b['cx']-b['w']/2))
    height = max(0, min(a['cy']+a['h']/2, b['cy']+b['h']/2)-max(a['cy']-a['h']/2, b['cy']-b['h']/2))
    intersection = width*height
    return intersection/(a['w']*a['h']+b['w']*b['h']-intersection)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    baseline, partial = [[json.loads(line) for line in (args.directory/f'{name}.detections.jsonl').read_text().splitlines()]
                         for name in ('baseline', 'partial')]
    assert len(baseline) == len(partial) == 100
    overlaps, confidences, differences = [], [], []
    strong_count = changed = 0
    for original, candidate in zip(baseline, partial):
        assert original['frame'] == candidate['frame']
        changed += len(original['boxes']) != len(candidate['boxes'])
        strong = [box for box in original['boxes'] if box['conf'] >= .5]
        available = [box for box in candidate['boxes'] if box['conf'] >= .35]
        strong_count += len(strong)
        # One-to-one, highest-overlap first within the same semantic class.
        pairs = sorted(((iou(a, b), ai, bi) for ai, a in enumerate(strong)
                        for bi, b in enumerate(available) if a['class'] == b['class']), reverse=True)
        used_a, used_b = set(), set()
        for overlap, ai, bi in pairs:
            if ai in used_a or bi in used_b:
                continue
            used_a.add(ai)
            used_b.add(bi)
            overlaps.append(overlap)
            confidences.append(available[bi]['conf'])
            differences.append(abs(strong[ai]['conf']-available[bi]['conf']))
    result = {'frames': len(baseline), 'changed_box_count_frames': changed,
              'baseline_detection_frames': sum(bool(row['boxes']) for row in baseline),
              'partial_detection_frames': sum(bool(row['boxes']) for row in partial),
              'baseline_boxes': sum(len(row['boxes']) for row in baseline),
              'partial_boxes': sum(len(row['boxes']) for row in partial),
              'strong_boxes': strong_count, 'strong_matched_iou90': sum(v >= .9 for v in overlaps),
              'strong_matched_iou80': sum(v >= .8 for v in overlaps),
              'worst_strong_iou': min(overlaps, default=0),
              'min_matched_confidence': min(confidences, default=0),
              'max_strong_confidence_difference': max(differences, default=0)}
    print(json.dumps(result, indent=2))
    assert strong_count > 0 and result['strong_matched_iou80'] == strong_count


if __name__ == '__main__':
    main()
