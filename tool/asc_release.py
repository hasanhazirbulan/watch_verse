#!/usr/bin/env python3
"""Prepares (and optionally submits) a new App Store version in one go.

Run it once the previous version is approved / Ready for Sale:

    pip install pyjwt cryptography requests
    ASC_ISSUER_ID=... python3 tool/asc_release.py 1.0.1 26            # prepare only
    ASC_ISSUER_ID=... python3 tool/asc_release.py 1.0.1 26 --submit   # and submit
    ASC_ISSUER_ID=... python3 tool/asc_release.py 1.0.1 27 --rebrand  # + rename metadata

What it does, in order:
1. Creates the App Store version (or reuses it if it already exists). A
   version still open after a rejection is reused and renumbered instead,
   since App Store Connect allows only one editable version at a time.
2. Sets the English "What's New" text (WHATS_NEW below) — skipped while
   nothing is live yet, because a first release has no "What's New".
   With --rebrand, also replaces OLD_NAME with NEW_NAME in every text field
   App Review reads: app name/subtitle, version description/keywords/
   promotional text, and the subscription group + subscription names
   (guideline 4.1 rejection, 2026-12: "WatchVerse" read as a copy of
   "ViewVerse").
3. Attaches the processed build with that build number.
4. Replaces the screenshot sets with build/screenshots/* (made by
   tool/app_store_screenshots.sh), one set per entry in SETS.
5. With --submit, submits the version for review. First-time
   subscriptions can't be attached through the API: the first run leaves a
   draft submission and stops; select the subscriptions on the version page
   in App Store Connect, then rerun with --submit.

Key: App Store Connect API key ASC_KEY_ID (default MG839P5X8H) at
~/.appstoreconnect/private_keys/AuthKey_<id>.p8, issuer from ASC_ISSUER_ID.
"""
import glob
import hashlib
import os
import sys
import time

import jwt
import requests

APP_ID = '6797998286'
KEY_ID = os.environ.get('ASC_KEY_ID', 'MG839P5X8H')
ISSUER = os.environ.get('ASC_ISSUER_ID')
LOCALE = 'en-US'
OLD_NAME, NEW_NAME = 'WatchVerse', 'Reelog'
# Full App Store name. Not just OLD_NAME swapped: the old name's
# "Movie & TV Tracker" tail was ViewVerse's exact tail too.
APP_NAME = 'Reelog: Movie & TV Diary'
# appStoreState values of a version that can still be edited and resubmitted.
EDITABLE = {'PREPARE_FOR_SUBMISSION', 'REJECTED', 'METADATA_REJECTED',
            'DEVELOPER_REJECTED', 'INVALID_BINARY'}

# screenshotDisplayType -> folder under build/screenshots.
SETS = {
    'APP_IPHONE_61': 'iphone_6_3',
    'APP_IPHONE_67': 'iphone_6_9',
    'APP_IPAD_PRO_3GEN_129': 'ipad_13',
    'APP_IPHONE_DUO': ['duo_outer', 'duo_inner'],
}

WHATS_NEW = """\
• Fits tonight: tell it how much time you have and see the movies and episode runs from your own lists that fit — optionally only what's on your streaming services.
• Common ground: on a friend's profile, see what's on both your watchlists, how often your ratings agree, and start a watch poll in one tap.
• Where you left off: shows you haven't touched in a month get a spoiler-free recap of the last episodes you watched.
• Redesigned Games hub, and layouts made for iPhone Duo, iPad and landscape.
• Fixes: subscriptions now end correctly, imported films show their hours right away, PNG profile photos work, and you can remove your photo."""

# Set with --rebrand. The pre-rename description claimed "no in-app
# purchases", which stopped being true when Pro/Patron shipped.
DESCRIPTION = """\
Reelog is a movie and TV diary that helps you decide what to watch next.

FITS TONIGHT
Tell it how much time you have — 30 minutes to 4 hours — and see the movies on your watchlist and the runs of next episodes that fit, optionally only what's on your streaming services.

COMMON GROUND
On a friend's profile, see the titles on both your watchlists, how often your ratings agree, and start a "What should we watch?" poll in one tap.

WHERE YOU LEFT OFF
Shows you haven't touched in a month get a spoiler-free recap of the last episodes you watched.

TRACK EVERYTHING
• Watchlist, ratings, favorites and a dated diary with rewatches and notes
• Episode tracking with Up Next, My Shows and upcoming air dates
• Custom lists and public lists you can follow
• Pick your region and services to see where to stream
• Stats: time watched, genres, busiest days, and a shareable Year in Review

WITH FRIENDS
Follow friends, see their activity, comment with GIFs, and vote in watch polls. Blocking and reporting are built in.

GAMES
Six free movie and TV games, including a daily movie puzzle, Frames, Title Wordle and Who's the Actor? No streaks — skip a day without losing anything.

YOUR DATA STAYS YOURS
Import your history from Letterboxd or IMDb, and export everything to CSV for free at any time. No ads. Delete your account from inside the app.

REELOG PRO AND PATRON (OPTIONAL)
Reelog is free to use. Optional auto-renewing subscriptions are available monthly or yearly:
• Pro: unlimited custom lists and advanced stats
• Patron: everything in Pro, plus profile themes and a Patron badge
Payment is charged to your Apple ID at confirmation of purchase. Subscriptions renew automatically unless cancelled at least 24 hours before the end of the current period; manage or cancel them in your App Store account settings.

Movie and TV data provided by The Movie Database (TMDB). Reelog uses the TMDB API but is not endorsed or certified by TMDB. Streaming availability data by JustWatch.

Terms of Use (EULA): https://watchvers.web.app/terms-of-service.html
Privacy Policy: https://watchvers.web.app/privacy-policy.html"""

PROMOTIONAL_TEXT = ('Log every movie and show you watch, find what fits tonight, '
                    'and see what you and your friends both want to watch. No ads.')
GROUP_NAME = 'Reelog Pro'
REVIEW_NOTES = (
    'Regarding the guideline 4.1 rejection: the app has been renamed from '
    '"WatchVerse" to "Reelog" (app name, icon, in-app text, screenshots, '
    'subscription names, description, legal pages). It has no association '
    'with "ViewVerse" or any other app. The subscription group is now '
    '"Reelog Pro". The only leftover is the demo account email, which '
    "contains the old name (it is only a login). The sandbox purchase sheet "
    "may still show the old name \"WatchVerse\" because the renamed app name "
    "and subscription group are pending this review; all App Store Connect "
    "metadata says Reelog.\n\n"
    'The app also supports "Continue as guest" from the login screen for '
    'browsing without an account; full social/profile features require '
    'sign-in with the credentials above.')

API = 'https://api.appstoreconnect.apple.com'


def _token():
    key = open(os.path.expanduser(
        f'~/.appstoreconnect/private_keys/AuthKey_{KEY_ID}.p8')).read()
    now = int(time.time())
    return jwt.encode(
        {'iss': ISSUER, 'iat': now, 'exp': now + 1100, 'aud': 'appstoreconnect-v1'},
        key, algorithm='ES256', headers={'kid': KEY_ID})


def call(method, path, body=None):
    r = requests.request(method, API + path, json=body,
                         headers={'Authorization': 'Bearer ' + _token()})
    if r.status_code >= 400:
        sys.exit(f'{method} {path} -> {r.status_code}\n{r.text[:1500]}')
    return r.json() if r.text else {}


def ensure_version(version):
    found = call('GET', f'/v1/apps/{APP_ID}/appStoreVersions'
                 f'?filter[versionString]={version}&filter[platform]=IOS')['data']
    if found:
        print(f'version {version}: exists ({found[0]["attributes"]["appStoreState"]})')
        return found[0]['id']
    open_versions = [v for v in call(
        'GET', f'/v1/apps/{APP_ID}/appStoreVersions?filter[platform]=IOS')['data']
        if v['attributes']['appStoreState'] in EDITABLE]
    if open_versions:
        v = open_versions[0]
        call('PATCH', f'/v1/appStoreVersions/{v["id"]}', {'data': {
            'type': 'appStoreVersions', 'id': v['id'],
            'attributes': {'versionString': version}}})
        print(f'version {v["attributes"]["versionString"]} '
              f'({v["attributes"]["appStoreState"]}): renumbered to {version}')
        return v['id']
    created = call('POST', '/v1/appStoreVersions', {'data': {
        'type': 'appStoreVersions',
        'attributes': {'platform': 'IOS', 'versionString': version},
        'relationships': {'app': {'data': {'type': 'apps', 'id': APP_ID}}}}})
    print(f'version {version}: created')
    return created['data']['id']


def localization(version_id):
    locs = call('GET', f'/v1/appStoreVersions/{version_id}'
                '/appStoreVersionLocalizations')['data']
    for loc in locs:
        if loc['attributes']['locale'] == LOCALE:
            return loc['id']
    sys.exit(f'no {LOCALE} localization on the version')


def attach_build(version_id, version, build_number):
    builds = call('GET', f'/v1/builds?filter[app]={APP_ID}'
                  f'&filter[version]={build_number}'
                  f'&filter[preReleaseVersion.version]={version}')['data']
    if not builds:
        sys.exit(f'build {version} ({build_number}) not found — upload it and '
                 'wait for processing to finish')
    state = builds[0]['attributes']['processingState']
    if state != 'VALID':
        sys.exit(f'build {build_number} is still {state}; rerun when processed')
    call('PATCH', f'/v1/appStoreVersions/{version_id}/relationships/build',
         {'data': {'type': 'builds', 'id': builds[0]['id']}})
    print(f'build {build_number}: attached')


def upload_screenshot(set_id, path):
    data = open(path, 'rb').read()
    shot = call('POST', '/v1/appScreenshots', {'data': {
        'type': 'appScreenshots',
        'attributes': {'fileName': os.path.basename(path), 'fileSize': len(data)},
        'relationships': {'appScreenshotSet': {
            'data': {'type': 'appScreenshotSets', 'id': set_id}}}}})['data']
    for op in shot['attributes']['uploadOperations']:
        chunk = data[op['offset']:op['offset'] + op['length']]
        headers = {h['name']: h['value'] for h in op['requestHeaders']}
        for attempt in range(4):  # the asset host drops connections now and then
            try:
                requests.request(op['method'], op['url'], data=chunk,
                                 headers=headers, timeout=120).raise_for_status()
                break
            except requests.RequestException:
                if attempt == 3:
                    raise
                time.sleep(5 * (attempt + 1))
    call('PATCH', f'/v1/appScreenshots/{shot["id"]}', {'data': {
        'type': 'appScreenshots', 'id': shot['id'],
        'attributes': {'uploaded': True,
                       'sourceFileChecksum': hashlib.md5(data).hexdigest()}}})


def replace_screenshots(loc_id):
    existing = {s['attributes']['screenshotDisplayType']: s['id'] for s in call(
        'GET', f'/v1/appStoreVersionLocalizations/{loc_id}/appScreenshotSets')['data']}
    for display_type, folders in SETS.items():
        folders = folders if isinstance(folders, list) else [folders]
        files = [f for d in folders
                 for f in sorted(glob.glob(f'build/screenshots/{d}/*.png'))][:10]
        if not files:
            print(f'{display_type}: no screenshots in {folders}, left as is')
            continue
        if display_type in existing:
            call('DELETE', f'/v1/appScreenshotSets/{existing[display_type]}')
        set_id = call('POST', '/v1/appScreenshotSets', {'data': {
            'type': 'appScreenshotSets',
            'attributes': {'screenshotDisplayType': display_type},
            'relationships': {'appStoreVersionLocalization': {
                'data': {'type': 'appStoreVersionLocalizations', 'id': loc_id}}}}}
                      )['data']['id']
        for f in files:
            upload_screenshot(set_id, f)
        print(f'{display_type}: uploaded {len(files)} screenshots')


def has_live_version():
    return any(v['attributes']['appStoreState'] == 'READY_FOR_SALE' for v in call(
        'GET', f'/v1/apps/{APP_ID}/appStoreVersions?filter[platform]=IOS')['data'])


def _rename(kind, item, fields, **fixed):
    attrs = {f: item['attributes'][f].replace(OLD_NAME, NEW_NAME)
             for f in fields if OLD_NAME in (item['attributes'].get(f) or '')}
    attrs.update({f: v for f, v in fixed.items() if item['attributes'].get(f) != v})
    if attrs:
        call('PATCH', f'/v1/{kind}/{item["id"]}', {'data': {
            'type': kind, 'id': item['id'], 'attributes': attrs}})
        print(f'{kind} {item["attributes"].get("locale", "")}: renamed {sorted(attrs)}')


def rebrand(version_id):
    infos = call('GET', f'/v1/apps/{APP_ID}/appInfos')['data']
    for info in infos:
        a = info['attributes']
        if a.get('appStoreState') == 'READY_FOR_SALE' or a.get('state') == 'READY_FOR_DISTRIBUTION':
            continue  # the live app info is read-only; the editable one follows
        for loc in call('GET', f'/v1/appInfos/{info["id"]}/appInfoLocalizations')['data']:
            _rename('appInfoLocalizations', loc, ['subtitle'], name=APP_NAME)
    for loc in call('GET', f'/v1/appStoreVersions/{version_id}'
                    '/appStoreVersionLocalizations')['data']:
        if loc['attributes']['locale'] == LOCALE:
            _rename('appStoreVersionLocalizations', loc, ['keywords', 'whatsNew'],
                    description=DESCRIPTION, promotionalText=PROMOTIONAL_TEXT)
        else:
            _rename('appStoreVersionLocalizations', loc,
                    ['description', 'keywords', 'promotionalText', 'whatsNew'])
    for group in call('GET', f'/v1/apps/{APP_ID}/subscriptionGroups')['data']:
        _rename('subscriptionGroups', group, ['referenceName'])
        for loc in call('GET', f'/v1/subscriptionGroups/{group["id"]}'
                        '/subscriptionGroupLocalizations')['data']:
            try:
                # customAppName set explicitly: left empty, StoreKit's sheet
                # kept showing the cached old app name under the product.
                _rename('subscriptionGroupLocalizations', loc, [],
                        name=GROUP_NAME, customAppName=NEW_NAME)
            except SystemExit as e:
                # Locked while a rejected submission still holds the group.
                print(f'subscription group name NOT renamed: {str(e)[:120]}…')
        for sub in call('GET', f'/v1/subscriptionGroups/{group["id"]}/subscriptions')['data']:
            # productId can't change; name is the internal reference name.
            try:
                _rename('subscriptions', sub, ['name', 'reviewNote'])
            except SystemExit as e:
                print(f'subscription {sub["attributes"]["productId"]} NOT renamed: '
                      f'{str(e)[:120]}…')
            for loc in call('GET', f'/v1/subscriptions/{sub["id"]}'
                            '/subscriptionLocalizations')['data']:
                _rename('subscriptionLocalizations', loc, ['name', 'description'])
    detail = call('GET', f'/v1/appStoreVersions/{version_id}'
                  '/appStoreReviewDetail')['data']
    if detail and detail['attributes'].get('notes') != REVIEW_NOTES:
        call('PATCH', f'/v1/appStoreReviewDetails/{detail["id"]}', {'data': {
            'type': 'appStoreReviewDetails', 'id': detail['id'],
            'attributes': {'notes': REVIEW_NOTES}}})
        print('review notes: set')


def submit(version_id):
    # After a rejection the old submission sits in UNRESOLVED_ISSUES, still
    # holding the version (and any first-time subscriptions), and App Store
    # Connect refuses a new one until it's resolved: resubmit that one.
    for old in call('GET', f'/v1/reviewSubmissions?filter[app]={APP_ID}'
                    '&filter[state]=UNRESOLVED_ISSUES')['data']:
        call('PATCH', f'/v1/reviewSubmissions/{old["id"]}', {'data': {
            'type': 'reviewSubmissions', 'id': old['id'],
            'attributes': {'submitted': True}}})
        print(f'resubmitted {old["id"]} for review')
        return
    # Reuse a draft (READY_FOR_REVIEW) left by an earlier run, else open one.
    drafts = call('GET', f'/v1/reviewSubmissions?filter[app]={APP_ID}'
                  '&filter[state]=READY_FOR_REVIEW')['data']
    if drafts:
        draft = drafts[0]
        print(f'reusing draft submission {draft["id"]}')
    else:
        draft = call('POST', '/v1/reviewSubmissions', {'data': {
            'type': 'reviewSubmissions', 'attributes': {'platform': 'IOS'},
            'relationships': {'app': {'data': {'type': 'apps', 'id': APP_ID}}}}})['data']
        print(f'created draft submission {draft["id"]}')
    items = call('GET', f'/v1/reviewSubmissions/{draft["id"]}/items')['data']
    if not items:
        call('POST', '/v1/reviewSubmissionItems', {'data': {
            'type': 'reviewSubmissionItems',
            'relationships': {
                'reviewSubmission': {'data': {'type': 'reviewSubmissions', 'id': draft['id']}},
                'appStoreVersion': {'data': {'type': 'appStoreVersions', 'id': version_id}}}}})
        items = [None]
        print('version added to draft')
    # Subscriptions never approved yet must ride along with the version.
    # The API can't attach first-time ones (2026-12: subscriptionSubmissions
    # answers 409 "has no pending version for submission", and
    # reviewSubmissionItems has no subscription relationship), so they're
    # added by hand on the version page in App Store Connect, into this
    # draft. Their state stays READY_TO_SUBMIT until the draft is submitted,
    # so the draft's item count is the only sign they're in: one item for
    # the version plus at least one per pending subscription.
    pending = []
    for group in call('GET', f'/v1/apps/{APP_ID}/subscriptionGroups')['data']:
        for sub in call('GET', f'/v1/subscriptionGroups/{group["id"]}/subscriptions')['data']:
            if sub['attributes']['state'] == 'READY_TO_SUBMIT':
                pending.append(sub['attributes']['productId'])
    if pending and len(items) < 1 + len(pending):
        sys.exit(
            f'NOT submitted: draft {draft["id"]} holds {len(items)} item(s), but '
            f'{len(pending)} subscription(s) still need first review: '
            f'{", ".join(pending)}.\nIn App Store Connect open the version page > '
            '"In-App Purchases and Subscriptions", select them (they join this '
            'draft), then rerun with --submit.')
    call('PATCH', f'/v1/reviewSubmissions/{draft["id"]}', {'data': {
        'type': 'reviewSubmissions', 'id': draft['id'],
        'attributes': {'submitted': True}}})
    print('submitted for review')


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 2 or not ISSUER:
        sys.exit(__doc__)
    version, build_number = args
    os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
    version_id = ensure_version(version)
    loc_id = localization(version_id)
    if '--rebrand' in sys.argv:
        rebrand(version_id)
    if has_live_version():
        call('PATCH', f'/v1/appStoreVersionLocalizations/{loc_id}', {'data': {
            'type': 'appStoreVersionLocalizations', 'id': loc_id,
            'attributes': {'whatsNew': WHATS_NEW}}})
        print("what's new: set")
    else:
        print("what's new: skipped (first release)")
    attach_build(version_id, version, build_number)
    replace_screenshots(loc_id)
    if '--submit' in sys.argv:
        submit(version_id)
    else:
        print('prepared; review it in App Store Connect, then rerun with --submit')


if __name__ == '__main__':
    main()
