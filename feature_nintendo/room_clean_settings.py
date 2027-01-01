from flask import Flask, jsonify, redirect, request

from app_types import Application


def setup(a: Application):
    global app
    app = a

    @app.route('/nintendo/settings/<device_name>', methods=['GET', 'POST'])
    def nintendo_settings(device_name):
        user = app.get_current_user()
        if not user:
            return "Unauthorized", 401

        key = f'nintendo_settings_{device_name}'

        if request.method == 'POST':
            for form_key in [
                'room_names_to_clean',
                'minimum_cleanliness'
            ]:
                form_value = request.json.get(form_key)
                user.SetItem(key, form_key, form_value)

            return jsonify(user.Get(key, {}))
      
        return redirect('/nintendo')