"""Direct Comskip and automatic-logo profiles; no channel configuration."""
import math
import csv
import re
import statistics

VERSION = 'auto-logo-conservative-2'
CONSERVATIVE_V1_PARAMETERS = dict(bridge=3, anchor=45, search=40, inset=2, dark=20,
                                 uniform=1000, maxInteriorLogo=.2, fallback=True)
BOUNDARY_PARAMETERS = dict(CONSERVATIVE_V1_PARAMETERS, frame_boundaries=True, corroborated_boundaries=True,
                           protect_verified_logo=True, card_guard=8)
PARAMETERS = BOUNDARY_PARAMETERS
MODERATE_PARAMETERS = dict(BOUNDARY_PARAMETERS, anchor=30, minimum_anchors=2,
                           maxInteriorLogo=.35, native_candidate_score=.8,
                           soft_native_boundaries=True, soft_both_boundaries=True,
                           soft_audio_ratio=.75, soft_search=40,
                           align_native_program_start=True, caption_transition_seconds=8,
                           protect_program_return=True)


def profile(mode='conservative'):
    if mode == 'comskip':
        return 'comskip-direct-1', dict(native_edl=True)
    if mode == 'conservative':
        return VERSION, dict(PARAMETERS)
    if mode == 'moderate':
        return 'auto-logo-moderate-1', dict(MODERATE_PARAMETERS)
    raise ValueError('Unsupported commercial detection mode')


def direct(native, duration):
    """Publish native EDL boundaries, normalizing only to the playback contract."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Invalid recording duration')
    ranges = []
    for block in native['raw_ranges']:
        a, b = block['start'], block['end']
        if not all(math.isfinite(v) for v in (a, b)) or a >= b:
            raise ValueError('Invalid Comskip marker')
        a, b = max(0., a), min(duration, b)
        if a < b:
            ranges.append(dict(start=a, end=b))
    merged = []
    for block in sorted(ranges, key=lambda r: r['start']):
        if merged and block['start'] <= merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], block['end'])
        else:
            merged.append(dict(block))
    return dict(ranges=merged, automatic_logo_reliable=False, anchor_count=0)


def read_features(path, duration, boundary=False):
    buckets, dark = {}, []
    events, audio = [], {}
    with open(path, newline='') as handle:
        if next(handle).strip() != 'sep=,':
            raise ValueError('Unsupported Comskip feature format')
        header = next(handle).strip().split(',')
        if header[:4] != ['frame', 'brightness', 'scene_change', 'logo']:
            raise ValueError('Unsupported Comskip feature columns')
        fps = float(header[17]) if boundary and len(header) > 17 else 30.
        if boundary and (not math.isfinite(fps) or not 1 <= fps <= 120):
            raise ValueError('Invalid feature frame rate')
        for row in csv.reader(handle):
            if len(row) < 17:
                raise ValueError('Incomplete Comskip feature row')
            t, logo = float(row[16]), float(row[3])
            if not math.isfinite(t) or not 0 <= t <= duration + 10 or logo not in (0, 1):
                raise ValueError('Invalid Comskip feature timeline')
            entry = buckets.setdefault(int(t), [0, 0])
            entry[0] += 1
            entry[1] += logo
            bright, uniform = float(row[1]), float(row[4])
            if bright <= 20 and uniform <= 1000:
                dark.append(dict(t=round(t, 3), brightness=bright, uniform=uniform))
            if boundary:
                scene, sound = float(row[2]), float(row[5])
                if not all(math.isfinite(v) for v in (scene, sound, bright, uniform)):
                    raise ValueError('Invalid boundary feature')
                if not 0 <= scene <= 500 or sound < -1:
                    raise ValueError('Invalid scene or audio feature')
                if dark and dark[-1]['t'] == round(t, 3) and bright <= 20 and uniform <= 1000:
                    dark[-1].update(t=t, frame_seconds=1/fps)
                if sound >= 0:
                    value = audio.setdefault(int(t), [0., 0])
                    value[0] += sound
                    value[1] += 1
                if scene <= 250:
                    events.append(dict(t=t, similarity=scene, sound=sound))
    if len(buckets) < max(1, math.floor(duration) - 1):
        raise ValueError('Feature decode did not cover the complete recording')
    features = {'rows': [dict(second=s, frames=v[0], logo=round(v[1]/v[0], 4))
                        for s, v in sorted(buckets.items())]}
    transitions = {'dark_frames': dark}
    if boundary:
        positive = [v[0]/v[1] for v in audio.values() if v[0] > 0]
        transitions.update(scene_events=events, sound_reference=statistics.median(positive) if positive else 0.)
    return features, transitions


BLOCK = re.compile(r'^\s*(\d+):([+-]{1,2})\s+\d+\s+\d+\s+\d+\s+\d+\s+\d+\s+([\d.]+)s\s+([\d.]+)s\s+([\d.]+)s\s+([\d.]+)\s+')


def read_native(log, edl, allow_empty=False):
    # Scan only the final native block table; do not retain the entire verbose log.
    cuts, active = [], False
    with open(log, errors='replace') as handle:
        for line in handle:
            if 'Block list after weighing' in line:
                cuts, active = [], True
            if not active:
                continue
            match = BLOCK.match(line)
            if match:
                tail = line.split()
                cuts.append(dict(start=float(match[3]), end=float(match[4]),
                                 duration=float(match[5]), score=float(match[6]),
                                 logo_fraction=float(tail[-6]), caption_type=tail[-1]))
    ranges = []
    try:
        with open(edl) as handle:
            for line in handle:
                values = line.split()
                if values:
                    ranges.append(dict(start=float(values[0]), end=float(values[1])))
    except FileNotFoundError:
        if not allow_empty:
            raise
    if not cuts:
        raise ValueError('Comskip did not provide native block diagnostics')
    return dict(native_blocks=cuts, raw_ranges=ranges)
def detect(features, transitions, native, duration, p):
    rows = features['rows']
    runs = []
    for r in rows:
        yes = r['logo'] >= 0.5
        if runs and runs[-1]['yes'] == yes:
            runs[-1]['end'] = r['second'] + 1
        else:
            runs.append({'start': r['second'], 'end': r['second'] + 1, 'yes': yes})
    for i in range(1, len(runs) - 1):
        if not runs[i]['yes'] and runs[i]['end'] - runs[i]['start'] <= p['bridge']:
            runs[i]['yes'] = True
    merged = []
    for r in runs:
        if merged and merged[-1]['yes'] == r['yes']:
            merged[-1]['end'] = r['end']
        else:
            merged.append(dict(r))
    anchors = [r for r in merged if r['yes'] and r['end'] - r['start'] >= p['anchor']]
    dark = []
    for f in transitions['dark_frames']:
        if f['brightness'] > p['dark'] or f['uniform'] > p['uniform']:
            continue
        if not dark or f['t'] - dark[-1]['end'] > 0.12:
            dark.append({'start': f['t'], 'end': f['t']})
        else:
            dark[-1]['end'] = f['t']
    if p.get('frame_boundaries'):
        frame_seconds = max((f.get('frame_seconds', 0.) for f in transitions['dark_frames']), default=0.)
        dark = [r for r in dark if 0.033 <= round(r['end']-r['start']+frame_seconds, 6) <= 3]
    else:
        dark = [r for r in dark if 0.033 <= r['end'] - r['start'] <= 3]
    cuts = native['native_blocks']
    candidates = []
    decisions = []
    out = []
    if len(anchors) >= p.get('minimum_anchors', 3):
        for a, z in zip(anchors, anchors[1:]):
            if 20 <= z['start'] - a['end'] <= 600:
                candidates.append({'start': a['end'], 'end': z['start'], 'origin': 'automatic_logo_gap'})
    if p['fallback']:
        for r in native['raw_ranges']:
            inside = [c for c in cuts if c['end'] > r['start'] + 0.01 and c['start'] < r['end'] - 0.01]

            def program(c):
                return c['logo_fraction'] >= 0.5 or c['caption_type'] == 'PAINTON'
            while inside and program(inside[0]):
                inside.pop(0)
            while inside and program(inside[-1]):
                inside.pop()
            if not inside or any((program(c) for c in inside)):
                continue
            candidates.append({'start': max(r['start'], inside[0]['start']), 'end': min(r['end'], inside[-1]['end']), 'origin': 'common_native_fallback'})
    if p.get('native_candidate_score') is not None:
        # Moderate can consider positively scored native blocks even when the
        # native engine did not publish them in its final EDL. Program-caption
        # and logo checks still apply; do not bridge intervening program blocks.
        groups, contiguous = [], False
        for block in cuts:
            if block['score'] < p['native_candidate_score'] or block['logo_fraction'] >= .5 or block['caption_type'] == 'PAINTON':
                contiguous = False
                continue
            if contiguous and groups and abs(block['start']-groups[-1]['end']) <= .2:
                groups[-1]['end'] = block['end']
            else:
                groups.append(dict(start=block['start'], end=block['end'], origin='moderate_native_score'))
            contiguous = True
        candidates.extend(groups)
    for c in candidates:
        if c['start'] < 60 or c['end'] >= duration - 1:
            decisions.append({**c, 'decision': 'defer_recording_edge'})
            continue
        starts = [r for r in dark if abs(r['end'] - c['start']) <= p['search'] and r['end'] >= c['start'] - 2]
        ends = [r for r in dark if abs(r['start'] - c['end']) <= p['search'] and r['start'] <= c['end'] + 2]
        soft = []
        # A strong logo gap and an independently dark opposite boundary are
        # required before scene/audio evidence can replace a missing black cut.
        soft_origin = c['origin'] == 'automatic_logo_gap' or p.get('soft_native_boundaries')
        if p.get('corroborated_boundaries') and soft_origin and (starts or ends or p.get('soft_both_boundaries')):
            volume = transitions.get('sound_reference', 0.)*p.get('soft_audio_ratio', .5)
            for event in transitions.get('scene_events', []):
                if not 0 <= event['similarity'] <= 250 or not 0 <= event['sound'] <= volume or volume <= 0:
                    continue
                if not starts and -2 <= event['t']-c['start'] <= p.get('soft_search', 12):
                    soft.append(dict(start=event['t'], end=event['t'], side='start'))
                if not ends and -p.get('soft_search', 12) <= event['t']-c['end'] <= 2:
                    soft.append(dict(start=event['t'], end=event['t'], side='end'))
            starts += [r for r in soft if r['side'] == 'start']
            ends += [r for r in soft if r['side'] == 'end']
        if not starts or not ends:
            decisions.append({**c, 'decision': 'defer_missing_dark_boundary'})
            continue
        a = min(starts, key=lambda r: abs(r['end'] - c['start']))['end'] + p['inset']
        z = min(ends, key=lambda r: abs(r['start'] - c['end']))['start'] - p['inset']
        if p.get('align_native_program_start'):
            containing = [v for v in cuts if v['start'] <= a < v['end']
                          and (v['logo_fraction'] >= .5 or v['caption_type'] == 'PAINTON')]
            if containing:
                end = max(v['end'] for v in containing)
                if end-a > p['search']:
                    decisions.append({**c, 'decision': 'defer_native_program_start'})
                    continue
                a = end+p['inset']
        def program_start(v):
            if v['caption_type'] == 'PAINTON':
                if c['origin'] == 'automatic_logo_gap' and v['duration'] <= p.get('caption_transition_seconds', 0) and v['logo_fraction'] < .1:
                    index = cuts.index(v)
                    if 0 < index < len(cuts)-1:
                        left, right = cuts[index-1], cuts[index+1]
                        if (left['score'] >= p.get('native_candidate_score', float('inf'))
                                and left['logo_fraction'] < .1 and right['logo_fraction'] < .1
                                and right['duration'] >= 20 and abs(v['start']-left['end']) <= .2
                                and abs(right['start']-v['end']) <= .2):
                            # A brief caption-format switch between logo-free
                            # ad-supported blocks is not itself a show return.
                            return False
                return True
            if v['logo_fraction'] < .7 or v['duration'] < 45:
                return False
            if not p.get('frame_boundaries'):
                return True
            # Native blocks can merge an advertisement with the following act.
            # A block-wide logo average must not protect its logo-free prefix.
            local = [r['logo'] for r in rows if v['start'] <= r['second'] < min(v['end'], v['start']+15)]
            return bool(local) and sum(local)/len(local) >= .7
        protected = [v for v in cuts if a < v['start'] < z and program_start(v)]
        if protected:
            z = min(z, protected[0]['start'] - p['inset'])
        if p.get('protect_program_return'):
            # An early sustained logo return near the endpoint can reveal a
            # native/scene boundary that landed after the show resumed. Keep
            # the safety inset and require a preceding long logo-free stretch.
            returns = [r['start'] for i, r in enumerate(merged) if i and r['yes']
                       and r['end']-r['start'] >= 8 and not merged[i-1]['yes']
                       and merged[i-1]['end']-merged[i-1]['start'] >= 20
                       and a+20 < r['start'] < z and r['start'] >= z-45]
            if returns:
                z = min(z, min(returns)-p['inset'])
        overlap = [r for r in rows if math.ceil(a) <= r['second'] < math.floor(z)]
        fraction = sum((r['logo'] for r in overlap)) / max(1, len(overlap))
        if z - a < 20 or z - a > 600 or fraction > p['maxInteriorLogo']:
            decisions.append({**c, 'decision': 'defer_interior_program_cue', 'fraction': fraction})
            continue
        evidence = [c['origin'], 'scene_audio_boundary' if soft else 'independent_dark_boundaries']
        pieces = [(a, z)]
        if p.get('protect_verified_logo'):
            for span in features.get('program_logo_spans', []):
                guard = max(p['inset'], p.get('card_guard', p['inset']))
                left, right = span['start']-guard, span['end']+guard
                pieces = [(x, min(y, left)) for x, y in pieces if x < left] + [(max(x, right), y) for x, y in pieces if y > right]
        for left, right in pieces:
            if right-left >= 20:
                out.append({'start': round(left, 3), 'end': round(right, 3), 'evidence': evidence})
        decision = {**c, 'decision': 'retain_refined', 'start': a, 'end': z, 'fraction': fraction}
        if pieces != [(a, z)]:
            decision.update(decision='retain_with_program_card_exclusion',
                            retained_ranges=[dict(start=x, end=y) for x, y in pieces if y-x >= 20])
        decisions.append(decision)
    union = []
    for r in sorted(out, key=lambda r: r['start']):
        if union and r['start'] <= union[-1]['end']:
            union[-1]['end'] = max(union[-1]['end'], r['end'])
            union[-1]['evidence'] = list(dict.fromkeys(union[-1]['evidence'] + r['evidence']))
        else:
            union.append(dict(r))
    return {'ranges': union, 'decisions': decisions, 'automatic_logo_reliable': len(anchors) >= p.get('minimum_anchors', 3), 'anchor_count': len(anchors), 'parameters': p}


W, H = 320, 180
def corr(a, z):
    aa = sum(a) / len(a)
    zz = sum(z) / len(z)
    n = sum(((x - aa) * (y - zz) for x, y in zip(a, z)))
    d = math.sqrt(sum(((x - aa) ** 2 for x in a)) * sum(((y - zz) ** 2 for y in z)))
    return n / d if d else 0
def crop(f, box):
    x, y, w, h = box
    return [f[j * W + i] for j in range(y, y + h) for i in range(x, x + w)]


def verify_logo(features, sample, protect_short=False):
    """Learn a template from this recording; abstain if examples disagree."""
    rows, runs = features['rows'], []
    for row in rows:
        yes = row['logo'] >= .5
        if runs and runs[-1]['yes'] == yes:
            runs[-1]['end'] = row['second'] + 1
        else:
            runs.append(dict(start=row['second'], end=row['second']+1, yes=yes))
    anchors = [r for r in runs if r['yes'] and r['end']-r['start'] >= 120]
    chosen = ([anchors[int(i*(len(anchors)-1)/min(5, len(anchors)-1))]
               for i in range(min(6, len(anchors)))] if len(anchors) > 1 else anchors)
    islands = [r for i, r in enumerate(runs) if r['yes'] and (3 if protect_short else 20) <= r['end']-r['start'] <= 120
               and 0 < i < len(runs)-1 and not runs[i-1]['yes'] and not runs[i+1]['yes']
               and runs[i-1]['end']-runs[i-1]['start'] >= (10 if protect_short else 20)
               and runs[i+1]['end']-runs[i+1]['start'] >= (10 if protect_short else 20)
               and runs[i+1]['end']-runs[i-1]['start'] <= 600]
    images = [sample(r['start']+(r['end']-r['start'])*f)
              for r in chosen for f in (1/3, 2/3)]
    if len(images) < 6:
        return dict(model=None, islands=[], reason='Insufficient stable logo examples')
    freq = {}
    for y in list(range(4, 54)) + list(range(126, 176)):
        for x in list(range(4, 80)) + list(range(240, 316)):
            j = y*W+x
            fraction = sum(abs(im[j+1]-im[j-1])+abs(im[j+W]-im[j-W]) >= 60
                           for im in images)/len(images)
            if fraction >= .65:
                freq[(x, y)] = fraction
    unseen, components = set(freq), []
    while unseen:
        seed = unseen.pop()
        stack, points = [seed], [seed]
        while stack:
            x, y = stack.pop()
            for dx in range(-4, 5):
                for dy in range(-3, 4):
                    point = (x+dx, y+dy)
                    if point in unseen:
                        unseen.remove(point)
                        stack.append(point)
                        points.append(point)
        x0, x1 = min(x for x, y in points)-2, max(x for x, y in points)+3
        y0, y1 = min(y for x, y in points)-2, max(y for x, y in points)+3
        w, h = x1-x0, y1-y0
        if len(points) >= 10 and 6 <= w <= 80 and 5 <= h <= 45:
            components.append(dict(box=[x0, y0, w, h], support=len(points),
                                   persistence=sum(freq[q] for q in points)/len(points)))
    models = []
    for component in components:
        patches = [crop(im, component['box']) for im in images]
        template = [statistics.median(v) for v in zip(*patches)]
        matches = [corr(patch, template) for patch in patches]
        retained = [i for i, score in enumerate(matches) if score >= .6]
        if protect_short and len(retained) >= max(8, math.ceil(.8*len(patches))) and len(retained) < len(patches):
            patches = [patches[i] for i in retained]
            template = [statistics.median(v) for v in zip(*patches)]
            matches = [corr(patch, template) for patch in patches]
        models.append(dict(component, template=template, training_matches=matches,
                           threshold=max(.35, min(matches)-.15),
                           reliable_for_rejection=min(matches) >= .6 and statistics.median(matches) >= .8,
                           rank=min(matches)*component['persistence']*math.sqrt(component['support'])))
    models.sort(key=lambda model: model['rank'], reverse=True)
    best, results = (models[0] if models else None), []
    if best:
        for island in islands:
            island_images = [sample(island['start']+(island['end']-island['start'])*fraction)
                             for fraction in (.25, .5, .75)]
            scores = [corr(crop(im, best['box']), best['template']) for im in island_images]
            rejected = best['reliable_for_rejection'] and all(s < best['threshold'] for s in scores)
            results.append(dict(island, template_correlations=scores, automatic_reject=rejected))
            card = protect_short and min(corr(crop(island_images[0], [80, 30, 160, 120]),
                                               crop(im, [80, 30, 160, 120])) for im in island_images[1:]) >= .9
            if card and best['reliable_for_rejection'] and min(scores) >= max(.6, best['threshold']):
                features.setdefault('program_logo_spans', []).append(dict(start=island['start'], end=island['end']))
            if rejected:
                for row in rows:
                    if island['start'] <= row['second'] < island['end']:
                        row['logo'] = 0
    return dict(model=best, islands=results)
