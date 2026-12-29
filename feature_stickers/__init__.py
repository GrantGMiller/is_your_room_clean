import datetime
import json

import pytz
from flask import jsonify, request

import slack
from app_types import Application
from feature_chores import Person
from slack import send_slack_message


def setup(a: Application):
    global app
    app = a

    @app.route('/stickers/random_emoji/<int:number>')
    def random_emoji(number: int):
        return jsonify(get_random_emoji(number))

    @app.route('/stickers/add/<int:person_id>', methods=['POST'])
    def add_sticker(person_id: int):

        person = app.get_person(person_id)
        if not person:
            return jsonify({"error": "Person not found"}), 404

        payload = request.get_json(silent=True)
        stickers = payload.get('stickers') if isinstance(payload, dict) else None
        if (
                not isinstance(stickers, list)
                or not stickers
                or any(
            not isinstance(sticker, str) or not sticker for sticker in stickers
        )
        ):
            return jsonify({"error": "A non-empty list of stickers is required"}), 400

        credits = person.get('sticker_credits', 0) or 0
        if len(stickers) != credits:
            return jsonify({"error": "Sticker count must match available credits"}), 400

        person["stickers"] = json.dumps(person.get_stickers() + stickers)
        person['sticker_credits'] = 0
        return jsonify(person.ui_safe())

    @app.route('/stickers/archive_now')
    def archive_now():
        result = archive_all_stickers()
        return jsonify({
            'message': 'archived all stickers',
            'persons affected': result
        })


def update_archive_sticker_job():
    with app.app_context():
        # archive the stickers weekly
        job_name = 'archive_stickers_weekly'
        job = app.jobs.Find(name=job_name)
        if job:
            job.Delete()
        startDT = datetime.datetime.now(pytz.utc).replace(hour=5, minute=0, second=0, microsecond=0)
        startDT -= datetime.timedelta(days=1)

        for _ in range(7):
            if startDT.weekday() == 6:  # job should run on Sunday
                break
            startDT += datetime.timedelta(days=1)

        new_job = app.jobs.RepeatJob(
            name=job_name,
            startDT=startDT,
            days=7,
            func=archive_all_stickers,
            errorCallback=slack.send_slack_error,
            successCallback=send_slack_message,
        )
        print('new_job=', new_job)
        send_slack_message('now utc=', datetime.datetime.now(pytz.utc))
        send_slack_message('new archive job=', new_job)

import random

# Common emoji Unicode ranges (start, end), inclusive
EMOJI_RANGES = [
    (0x1F600, 0x1F64F),  # Emoticons (smileys)
    (0x1F300, 0x1F5FF),  # Misc symbols & pictographs
    (0x1F680, 0x1F6FF),  # Transport & map symbols
    (0x1F900, 0x1F9FF),  # Supplemental symbols & pictographs
    (0x2600, 0x26FF),  # Misc symbols
    (0x2700, 0x27BF),  # Dingbats
]


def random_emoji():
    start, end = random.choice(EMOJI_RANGES)
    return chr(random.randint(start, end))


def get_random_emoji(number: int):
    ret = []
    for i in range(number):
        ret.append(random_emoji())
    return ret


def archive_all_stickers():
    with app.app_context():
        send_slack_message('Starting archive_all_stickers job')
        ret = []
        for person in app.db.FindAll(Person):
            if not person:
                continue
            archive_stickers(person['id'])
            ret.append(person.get('name', None))
        return ret


def archive_stickers(person_id: int):
    with app.app_context():
        send_slack_message('Starting archive_stickers for person_id=', person_id)
        person = app.get_person(person_id)
        if not person:
            return jsonify({"error": "Person not found"}), 404
        old_archive = person.Get('sticker_archive', []) or []
        new_archive = old_archive + person.get_stickers()
        person.Set('sticker_archive', new_archive)
        person.Set('stickers', [])
        return jsonify(person.ui_safe())
