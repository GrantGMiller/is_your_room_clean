import random
import string
from typing import cast

import flask_login
from flask import request, jsonify, send_file, flash, redirect, render_template
from flask_dictabase import Dictabase

import config
from app_types import Application
from feature_chores.models import Person
from ring.user import RingUser, RingImage

app: Application


def setup(a: Application):
    global app
    app = a
    app.db = cast(Dictabase, app.db)
    setup_api_endpoints(app)
    setup_ui_endpoints(app)


def setup_api_endpoints(app):
    @app.route('/api/get_devices', methods=['GET'])
    def api_get_devices():
        ring_user = get_user_from_api_request()
        if ring_user:
            return jsonify(ring_user.get_devices())
        else:
            return jsonify({'error': 'no user found'}), 404

    @app.route('/api/get_snapshot/<device_id>')
    def api_get_snapshot(device_id):
        ring_user = get_user_from_api_request()
        if not ring_user:
            return jsonify({'error': 'no user found'}), 404
        img_id = ring_user.get_snapshot(device_id)
        img: RingImage = app.db.FindOne(RingImage, id=img_id)
        if img:
            return send_file(img['image_path'])
        else:
            return 'no image found', 404

    @app.route('/api/get_summary/<device_id>')
    def api_get_summary(device_id):
        ring_user = get_user_from_api_request()
        if not ring_user:
            return jsonify({'error': 'no user found'}), 404
        img_id = ring_user.get_snapshot(device_id)
        img: RingImage = app.db.FindOne(RingImage, id=img_id)
        if img:
            return jsonify(img)
        else:
            return 'no image found', 404

    @app.route('/api/chores/persons', methods=['GET'])
    def api_get_chores_persons():
        ring_user = get_user_from_api_request()
        print('61 ring_user=', ring_user)
        if ring_user:
            ret = []
            persons = app.db.FindAll(Person, owner_id=ring_user['id'])

            for person in persons:
                print('65 person=', person)
                ret.append(person.ui_safe())

            print('66 persons=', ret)
            return jsonify(ret)
        else:
            return jsonify({'error': 'no user found'}), 404

    @app.route('/api/chores/remaining_chores/<person_id>', methods=['GET'])
    def api_get_remaining_chores(person_id):
        ring_user = get_user_from_api_request()
        if ring_user:
            person: Person = app.db.FindOne(Person, owner_id=ring_user['id'], id=int(person_id))
            if person:
                number_undone_chores = person.get_number_of_undone_chores()
                return jsonify({'number_of_undone_chores': number_undone_chores, 'person_id': person_id})
            else:
                return jsonify({'error': 'no person found'}), 404
        else:
            return jsonify({'error': 'no user found'}), 404

    @app.route('/api/chores/redeem_game_time/<person_id>', methods=['POST'])
    def api_redeem_game_time(person_id):
        amount_of_time_to_redeem = int(request.json.get('amount_of_time_to_redeem', 0))
        ring_user = get_user_from_api_request()
        if ring_user:
            person: Person = app.db.FindOne(Person, owner_id=ring_user['id'], id=int(person_id))
            if person:
                if person.get('nintendo_time', 0) >= amount_of_time_to_redeem:
                    person['nintendo_time'] = person['nintendo_time'] - amount_of_time_to_redeem
                    return jsonify({'message': 'game time redeemed successfully',
                                    'amount_of_time_redeemed': amount_of_time_to_redeem, 'person': person.ui_safe()})
                else:
                    return jsonify({'message': 'not enough time to redeem'}), 403
            else:
                return jsonify({'error': 'no person found'}), 404
        else:
            return jsonify({'error': 'no user found'}), 404


NUM_MASKED_CHARS = 5


def setup_ui_endpoints(app):
    @app.route('/api')
    def api():
        ring_user: RingUser = app.get_current_user()
        print('ring_user=', ring_user)

        current_api_key = ring_user and ring_user.get('api_key', '') or ''

        masked_key = current_api_key[:NUM_MASKED_CHARS] + '*' * (len(current_api_key) - NUM_MASKED_CHARS)
        return render_template(
            'api-key.html',
            ring_user=ring_user,
            current_api_key_masked=masked_key,
            base_url=config.SERVER_HOST_URL
        )

    @app.route('/get_new_api_key')
    def get_new_api_key():
        ring_user = app.db.FindOne(
            RingUser,
            account_id=flask_login.current_user.get('account_id', None)
        )
        if not ring_user:
            flash('unknown user', 'warning')
            redirect('/dashboard')

        new_api_key = ''.join(random.choice(string.hexdigits) for _ in range(256))
        ring_user['api_key'] = new_api_key
        return new_api_key

    @app.route('/delete_api_key', methods=['POST'])
    def api_delete_key():
        ring_user: RingUser = app.get_user()
        if ring_user:
            ring_user['api_key'] = None
        return redirect('/api')


def get_user_from_api_request():
    if not request.headers.get('X-API-KEY', None):
        # if the key is empty, return none
        return None

    user = app.db.FindOne(
        RingUser,
        api_key=request.headers.get('X-API-KEY')
    )
    if not user:
        return None
    ring_user = user.get_ring_user()
    return ring_user
