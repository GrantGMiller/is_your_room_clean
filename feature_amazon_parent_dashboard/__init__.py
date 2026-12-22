from urllib.parse import unquote

import amazon_parent_dashboard
from amazon_parent_dashboard import ParentDashboard
from flask import render_template, flash, redirect, request, jsonify

import config
from app_types import Application


def setup(a: Application):
    global app
    app = a

    @app.route('/amazon', methods=['GET', 'POST'])
    def amazon_endpoint():
        user = app.get_current_user()
        if not user:
            flash('Unrecognized user', 'danger')
            return redirect('/')

        try:
            pd = get_parent_dashboard()
        except Exception as e:
            flash(str(e), 'danger')
            return render_template(
                "amazon/no_auth.html",
            )

        if request.method == 'POST':

            cookie_string = str(request.form.get('cookie_string'))

            if cookie_string:
                user.Set('amazon_cookies', amazon_parent_dashboard._parse_cookies(unquote(cookie_string)))
                pd = get_parent_dashboard()

        if not pd:
            return render_template(
                "amazon/no_auth.html",
            )

        try:
            return render_template(
                'amazon/assign_devices.html',
                parent_dashboard=pd,
                persons=list(app.get_all_user_persons()),
                assigned_devices=user.GetItem('amazon', 'assigned_devices', {}) or {},
                user=user,
            )
        except Exception as e:
            flash('error 52: ' + str(e), 'danger')
            return render_template(
                "amazon/no_auth.html",
            )

    @app.route('/amazon/assign', methods=['POST'])
    def amazon_assign_device():
        person_id = request.form.get('person_id', type=int)
        amazon_child_name = request.form.get('amazon_child_name')

        user = app.get_current_user()
        if not user:
            return jsonify({'error': 'Unrecognized user', 'category': 'danger'}), 404

        if person_id is None:
            return jsonify({'error': 'Person ID not provided', 'category': 'danger'}), 404

        person = app.get_person(person_id)
        if not person:
            return jsonify({'error': 'Person not found', 'category': 'danger'}), 404

        pd = get_parent_dashboard()
        if not pd:
            return jsonify({'error': 'ParentDashboard not configured', 'category': 'danger'}), 404

        data = user.GetItem('amazon', 'assigned_devices', {}) or {}
        data[str(person_id)] = amazon_child_name
        user.SetItem('amazon', 'assigned_devices', data)

        return jsonify({
            'message': f'Assigned Amazon Child {amazon_child_name} for person {person["name"]}',
            'user': user.ui_safe()
        })

    @app.route('/amazon/settings', methods=['POST'])
    def amazon_settings():
        user = app.get_current_user()
        if not user:
            return jsonify({'error': 'Unrecognized user', 'category': 'danger'}), 404

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get('state'), bool):
            return jsonify({'error': 'Invalid setting state', 'category': 'danger'}), 400

        state = payload['state']
        user.Set('amazon_require_complete_chores', bool(state))
        return jsonify({'amazon_require_complete_chores': bool(state)})

    @app.route('/amazon/unassign/<int:person_id>')
    def amazon_unassign_device(person_id):
        user = app.get_current_user()
        if not user:
            return jsonify({'error': 'Unrecognized user', 'category': 'danger'}), 404

        data = user.GetItem('amazon', 'assigned_devices', {}) or {}
        if str(person_id) in data:
            del data[str(person_id)]
            user.SetItem('amazon', 'assigned_devices', data)
            return jsonify({'message': f'Unassigned device for person {person_id}'})
        else:
            return jsonify({'error': 'No device assigned to this person', 'category': 'danger'}), 404

    @app.route('/amazon/add_bonus_time/<int:person_id>/<int:minutes>', methods=['GET', 'POST'])
    def amazon_add_bonus_time(person_id, minutes):
        user = app.get_current_user()
        if not user:
            return jsonify({'error': 'Unrecognized user', 'category': 'danger'}), 404

        user = user.get_ring_user()
        person = app.get_person(person_id)
        if not person:
            return jsonify({'error': 'Person not found', 'category': 'danger'}), 404

        if minutes > (person.get('nintendo_time', 0) or 0):
            return jsonify({'error': 'Not enough Nintendo time available', 'category': 'danger'}), 404

        pd = get_parent_dashboard()
        if not pd:
            return jsonify({'error': 'Amazon not configured', 'category': 'danger'}), 404

        data = user.GetItem('amazon', 'assigned_devices', {}) or {}
        if str(person_id) not in data:
            return jsonify({'error': 'No device assigned to this person', 'category': 'danger'}), 404

        try:
            pd.add_bonus_time(
                child_name=data[str(person_id)],
                minutes=minutes,
            )
        except Exception as e:
            return jsonify({'error': str(e), 'category': 'danger'}), 500

        if not request.args.get('dont_subtract_nintendo_time', type=bool):
            person['nintendo_time'] = person.get('nintendo_time', 0) - minutes

        return jsonify({'message': f'Added amazon bonus time {minutes} minutes for person {person["name"]}'})

    @app.route('/amazon/logout')
    def amazon_logout():
        user = app.get_current_user()
        if not user:
            flash('Unrecognized user', 'danger')
            return redirect('/')

        user.Set('amazon_cookies', None)
        flash('Logged out of Parent Dashboard', 'success')
        return redirect('/amazon')
        return jsonify(user.ui_safe())


def get_parent_dashboard():
    with app.app_context():
        user = app.get_current_user()
        if not user:
            return None
        user = user.get_ring_user()

        try:
            pd = ParentDashboard(
                get_cookies=user.get_amazon_cookies,
                save_cookies=user.save_amazon_cookies,
                debug='localhost' in config.SERVER_HOST_URL
            )
            return pd
        except Exception as e:
            print(f"Error initializing ParentDashboard: {e}")
            flash('Error initializing ParentDashboard: ' + str(e), 'danger')
            return None
