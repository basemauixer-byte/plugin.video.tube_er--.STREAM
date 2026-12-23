# -*- coding: utf-8 -*-

##############################################################################
#
# Addon: plugin.video.tube_er
# Module: playback_helpers.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################


from urllib.parse import (
    urlencode,
    quote
)





def normalize_dash_audio_streams(dash_audio):
    if len(dash_audio) > 1:
        return [dash_audio[-1]]
    return dash_audio



def append_headers_to_url(url, headers):
    if not headers:
        return url
    parts = []
    for key, value in headers.items():
        if key and value:
            parts.append("{}={}".format(quote(str(key)), quote(str(value))))
    if parts:
        return url + '|' + '&'.join(parts)
    return url



def encode_inputstream_headers(headers):
    if headers is None:
        return None
    return urlencode(headers)



def should_filter_by_max_width(width, maxwidth):
    return width is not None and width > maxwidth



def should_replace_raw_candidate(current_format, candidate_format):
    if current_format is None:
        return True

    current_width = current_format.get('width')
    candidate_width = candidate_format.get('width')

    if candidate_width is None:
        return False
    if current_width is None:
        return True

    return candidate_width > current_width



def pick_best_dash_video_format(dash_video, maxwidth):
    if not dash_video:
        return None

    best_within_limit = None
    for format_info in dash_video:
        width = format_info.get('width')
        if width is None or width > maxwidth:
            continue
        if best_within_limit is None or width > best_within_limit.get('width', 0):
            best_within_limit = format_info

    if best_within_limit is not None:
        return best_within_limit
    return dash_video[-1]



def analyze_formats(formats):
    have_video = False
    have_audio = False
    dash_video = []
    dash_audio = []

    for fmt in formats:
        vcodec = fmt.get('vcodec', 'none')
        acodec = fmt.get('acodec', 'none')

        if vcodec != 'none':
            have_video = True
        if acodec != 'none':
            have_audio = True

        container = fmt.get('container', '')
        if vcodec != 'none' and acodec == 'none' and container in ['mp4_dash', 'webm_dash']:
            dash_video.append(fmt)
        if vcodec == 'none' and acodec != 'none' and container in ['m4a_dash', 'webm_dash']:
            dash_audio.append(fmt)

    return have_video, have_audio, dash_video, normalize_dash_audio_streams(dash_audio)
