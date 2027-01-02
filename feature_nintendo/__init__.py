import datetime
from typing import cast

from flask import flash, jsonify, render_template, request
from flask_dictabase import Dictabase
from flask_jobs import Job
from ns_parental_controls import ParentalControl

import config
from app_types import Application
from feature_chores.models import Person, get_utc_from_users_time
from ring.helpers import get_user
from slack import send_slack_message
from .rewards import setup as setup_rewards
from .room_clean_settings import setup as setup_room_clean_settings


def setup(a: Application):
    global app
    app = a
    setup_rewards(app)
    setup_room_clean_settings(app)

    @app.route('/nintendo')
    def nintendo():
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])

        if not ns.access_token or not ns.session_token:
            return render_template('nintendo/not_auth.html', auth_url=ns.get_auth_url())

        ns.get_device('')  # updates the devices_map

        device_names = list(
            (user.GetItem('nintendo', 'device_map', {}) or {}).keys()
        )
        device_room_settings = {
            device_name: user.Get(f'nintendo_settings_{device_name}', {})
            for device_name in device_names
        }

        return render_template(
            'nintendo/authorized.html',
            device_names=device_names,
            all_room_names=user.get_devices_names(),
            device_room_settings=device_room_settings,
            revoke_at_end_of_day=user.GetItem(
                'nintendo', 'revoke_at_end_of_day', False
            ),
            persons=app.get_all_user_persons(),
            nintendo_rewards=user.Get('nintendo_rewards', {}) or {}
        )

    @app.route('/nintendo/revoke_at_end_of_day', methods=['POST'])
    def set_revoke_at_end_of_day():
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        payload = request.get_json(silent=True)
        should_revoke = (
            payload.get('revoke_at_end_of_day')
            if isinstance(payload, dict)
            else None
        )
        if not isinstance(should_revoke, bool):
            return jsonify({'error': 'revoke_at_end_of_day must be a boolean'}), 400

        user.SetItem('nintendo', 'revoke_at_end_of_day', should_revoke)
        reshedule_revoke_nintendo_time_job(user_id=user['id'], should_revoke=should_revoke)

        return jsonify({'revoke_at_end_of_day': should_revoke})

    @app.route('/nintendo/auth', methods=['POST'])
    def nintendo_auth():
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])
        if not request.json:
            return jsonify({'error': 'Missing JSON payload'}), 400
        auth_link = request.json.get('auth_link')
        if not auth_link:
            return jsonify({'error': 'Missing auth_link in JSON payload'}), 400
        print('44 auth_link=', auth_link)
        ns.process_auth_link(auth_link)

        if ns.access_token:
            return jsonify('nintendo account authorized')
        else:
            flash('Failed to link Nintendo account')
            return jsonify('nintendo account not authorized'), 401

    @app.route('/nintendo/get_allowed_playtime_today/<device_name>')
    def get_allowed_playtime_today(device_name):
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401
        user = user.get_ring_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])
        allowed_playtime = ns.get_allowed_playtime_today(device_name)
        return jsonify({'allowed_playtime_today': allowed_playtime})

    @app.route('/nintendo/get_today_playtime_minutes/<device_name>')
    def get_today_playtime_minutes(device_name):
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401
        user = user.get_ring_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])
        today_playtime_minutes = ns.get_today_playtime_minutes(device_name)
        return jsonify({'today_playtime_minutes': today_playtime_minutes})

    @app.route('/nintendo/lock_device/<device_name>', methods=['POST'])
    def lock_device(device_name):
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])
        ns.lock_device(device_name, True)
        return jsonify({'status': 'success', 'message': f'Device {device_name} locked successfully'})

    @app.route('/nintendo/unlock_device/<device_name>', methods=['POST'])
    def unlock_device(device_name):
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])
        ns.lock_device(device_name, False)
        return jsonify({'status': 'success', 'message': f'Device {device_name} unlocked successfully'})

    @app.route('/nintendo/add_time/<device_name>', methods=['POST'])
    def add_time(device_name):
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])
        minutes = request.json.get('minutes', 0) if request.json else 0
        ns.add_playtime_minutes_for_today(device_name, minutes)
        return jsonify({'status': 'success', 'message': f'Added {minutes} minutes to device {device_name}'})

    @app.route('/nintendo/set_time/<device_name>/<int:minutes>', methods=['POST'])
    def set_time(device_name, minutes):
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        ns = get_ns_manager(user['id'])
        ns.set_playtime_minutes_for_today(device_name, minutes)
        return jsonify({'status': 'success', 'message': f'Set device {device_name} playtime to {minutes} minutes'})

    @app.route('/nintendo/transfer_remaining_time/<device_name>', methods=['POST'])
    def transfer_remaining_time(device_name):
        user = app.get_current_user()
        if not user:
            return "User not authenticated", 401

        payload = request.get_json(silent=True)
        person_id = payload.get('person_id') if isinstance(payload, dict) else None
        if isinstance(person_id, bool) or not isinstance(person_id, int):
            return jsonify({'error': 'A valid person is required'}), 400

        person = app.db.FindOne(Person, id=person_id, owner_id=user['id'])
        if not person:
            return jsonify({'error': 'Person not found'}), 404

        ns = get_ns_manager(user['id'])
        allowed_minutes = int(ns.get_allowed_playtime_today(device_name))
        played_minutes = ns.get_today_playtime_minutes(device_name)
        remaining_minutes = max(0, allowed_minutes - played_minutes)
        if remaining_minutes <= 0:
            return jsonify({'error': 'No remaining time to transfer'}), 400

        ns.set_playtime_minutes_for_today(device_name, 0)
        person['nintendo_time'] = (
                                          person.get('nintendo_time', 0) or 0
                                  ) + remaining_minutes

        return jsonify({
            'minutes_transferred': remaining_minutes,
            'person_name': person['name'],
        })


def save_state(**kwargs):
    app.db = cast(Dictabase, app.db)
    with app.app_context():
        user = get_user(kwargs['user_id'])
        if not user:
            return

        for key, value in kwargs.items():
            if user.GetItem('nintendo', key, None) != value:
                print('nintendo save_state', key, '=', value)
                user.SetItem(f'nintendo', key, value)


def load_state(**kwargs):
    print('load_state kwargs:', kwargs)
    with app.app_context():
        user = get_user(kwargs['user_id'])
        if not user:
            return

        if 'user_id' in kwargs:
            user.SetItem(f'nintendo', 'user_id', kwargs['user_id'])

    return user.Get('nintendo', {})


def get_ns_manager(user_id):
    print('get_ns_manager(user_id:', user_id)
    with app.app_context():
        ns = ParentalControl(
            save_state_callback=save_state,
            load_state_callback=load_state,
            callback_kwargs={'user_id': user_id},
            # debug=True
        )
        # print('ns=', ns)
        # print('ns.callback_kwargs=', ns.callback_kwargs)
        return ns


def get_device_names(user_id: int):
    with app.app_context():
        user = get_user(user_id)
        if not user:
            return []
        device_names = (user.GetItem('nintendo', 'device_map', {}) or {}).keys()
        return list(device_names)


def get_person_assigned_to_device(user_id: int, device_name: str):
    with app.app_context():
        user = get_user(user_id)
        if not user:
            return None
        for person in app.db.FindAll(Person, owner_id=user['id']):
            if person.get('nintendo_device_name', None) == device_name:
                return person
        return None


def revoke_nintendo_time(user_id: int):
    '''
    This removes any remaining time from all Nintendo devices and 
    adds it the the user assigned to that device.
    '''
    print(f'Revoking Nintendo time for user_id={user_id}')
    with app.app_context():
        ns = get_ns_manager(user_id)
        for device_name in get_device_names(user_id):
            minutes_used = ns.get_today_playtime_minutes(device_name)
            minutes_allowed = int(ns.get_allowed_playtime_today(device_name))
            unused_minutes = max(0, (minutes_allowed - minutes_used))

            person_assigned = get_person_assigned_to_device(user_id, device_name)
            if person_assigned:
                ns.set_playtime_minutes_for_today(device_name, 0)
                person_assigned['nintendo_time'] = (
                                                           person_assigned.get('nintendo_time', 0) or 0
                                                   ) + unused_minutes
                ns.lock_device(device_name, True)
                send_slack_message(
                    f"Revoked {unused_minutes} minutes from {person_assigned['name']} for device {device_name}")


def reshedule_revoke_nintendo_time_job(user_id: int, should_revoke: bool):
    print(f'Rescheduling revoke_nintendo_time_job for user_id={user_id}, should_revoke={should_revoke}')
    job_name = f'revoke_nintendo_time_{user_id}'
    with app.app_context():
        # delete existing job if it exists
        existing_job = app.jobs.GetJob(job_name)
        existing_job = cast(Job, existing_job)
        if existing_job:
            existing_job.Delete()

        if should_revoke and 'localhost' not in config.SERVER_HOST_URL:
            user = get_user(user_id)
            if not user:
                return 'User not found', 404

            user = user.get_ring_user()
            if not user:
                return 'User not found', 404

            dt_usertz = datetime.datetime.now(user.get_timezone()).replace(hour=23, minute=50, second=0, microsecond=0)
            print('dt_usertz=', dt_usertz)
            dt_utc = get_utc_from_users_time(dt_usertz, user)
            new_job = app.jobs.RepeatJob(
                startDT=dt_utc,
                name=job_name,
                func=revoke_nintendo_time,
                args=(user_id,),
                days=1,
            )
            print('new_job=', new_job)

        return None
