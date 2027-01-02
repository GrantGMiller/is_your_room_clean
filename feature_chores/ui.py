import base64
import datetime
import time
from io import BytesIO
from typing import cast

import flask_login
import pyqrcode
import pytz
from flask import Flask, session,flash, redirect, render_template, request, jsonify
from flask_dictabase import Dictabase

from app_types import Application
import config
from feature_chores import clear_completed_chores, helpers
from feature_chores import update_job_clear_completed_chores
from feature_chores import wizard
from feature_chores.models import (
    Chore,
    Person,
    assign_chore_to_persons,
    setup as setup_chores_models,
    get_user_local_dt_from_utc,
    get_utc_from_users_time,
)
from ring.user import RingUser, get_current_wall_user
from feature_nintendo import get_device_names

app: Application


def _set_tag_enabled(user, tag_name: str, enabled: bool) -> None:
    if enabled:
        user.enabled_tag(tag_name)
    else:
        user.disable_tag(tag_name)

    chores = app.db.FindAll(Chore, owner_id=user["id"])
    for chore in chores:
        if tag_name in (chore.get("tags") or []):
            chore["enabled"] = enabled
            if not enabled:
                chore.unassign_all()


def run_scheduled_tag_update(user_id: int, tag_name: str, enabled: bool) -> None:
    print(f"Running scheduled tag update for user {user_id}, tag {tag_name}, enabled {enabled}")
    with app.app_context():
        user = app.get_user(user_id)
        if user is None:
            raise LookupError(f"User {user_id} was not found for scheduled tag update")
        _set_tag_enabled(user, tag_name, enabled)




def setup(a: Application):
    global app
    app = a
    app.db = cast(Dictabase, app.db)
    wizard.setup(app)
    helpers.setup(app)
    setup_chores_models(app)

    @app.route("/chores/person/edit", methods=["GET", "POST"])
    @app.route('/chores/person/add', methods=["GET"])
    def edit_person():

        user = app.get_current_user()
        if not user:
            return "User not found", 404
        
        assigned_chores = app.db.FindAll(Chore, owner_id=user['id'])
        person_id = request.args.get("id", type=int)
        person = app.db.FindOne(Person, id=person_id,
                                owner_id=user['id']) if person_id is not None else None
        assigned_chores = [chore for chore in assigned_chores if person_id in chore.get_assigned_to_ids()]

        if request.method == 'GET':

            mode = 'edit' if person is not None else 'add'
            return render_template(
                "chores/person_edit.html",
                person=person,
                mode=mode,
                assigned_chores=assigned_chores,
                device_names=get_device_names(user['id'])
            )

        elif request.method == "POST":
            person_id = request.args.get("id", type=int)
            name = request.form.get("name", "").strip()
            color = request.form.get("color", "primary")
            nintendo_device_name = request.form.get("nintendo_device_name", "")
            try:
                nintendo_time = int(request.form.get("nintendo_time", "0"))
            except ValueError:
                return "Nintendo time must be a whole number", 400
            if nintendo_time < 0:
                return "Nintendo time cannot be negative", 400
            if nintendo_device_name and nintendo_device_name not in get_device_names(
                user['id']
            ):
                return "Invalid Nintendo device", 400
            allowed_colors = {
                "primary",
                "secondary",
                "success",
                "danger",
                "warning",
                "info",
                "light",
                "dark",
            }
            if name:
                person = app.db.FindOne(Person, id=person_id, owner_id=user['id'])
                if not person:
                    person = app.db.New(
                        Person,
                        name=name,
                        color=color if color in allowed_colors else "primary",
                        nintendo_device_name=nintendo_device_name,
                        nintendo_time=nintendo_time,
                        owner_id=app.get_current_user()['id'],
                    )
                else:
                    person['name'] = name
                    person['nintendo_device_name'] = nintendo_device_name
                    person['nintendo_time'] = nintendo_time
                    if color in allowed_colors:
                        person['color'] = color

                if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    return jsonify(person.ui_safe())

                return redirect("/chores/overview")

        return render_template(
            "chores/person_edit.html",
            person=person,
            mode='edit',
            assigned_chores=assigned_chores,
            device_names=get_device_names(user['id'])
               
                                  
        )

    @app.route("/chores/person/<int:person_id>/sticker-credits", methods=["POST"])
    def update_person_sticker_credits(person_id):
        user = app.get_current_user()
        if not user:
            return jsonify({"error": "authentication required"}), 401

        payload = request.get_json()
        sticker_credits = (
            payload.get("sticker_credits") if isinstance(payload, dict) else None
        )
        if (
            isinstance(sticker_credits, bool)
            or not isinstance(sticker_credits, int)
            or sticker_credits < 0
        ):
            return (
                jsonify({"error": "sticker_credits must be a non-negative integer"}),
                400,
            )

        person = app.db.FindOne(Person, id=person_id, owner_id=user["id"])
        if person is None:
            return jsonify({"error": "person not found"}), 404

        person["sticker_credits"] = sticker_credits
        return jsonify(person.ui_safe())

    @app.route("/chores/person/delete", methods=["POST"])
    def delete_person():
        person_id = request.args.get("id", type=int)
        user = app.get_current_user()
        person = (
            app.db.FindOne(Person, id=person_id, owner_id=user["id"])
            if person_id is not None and user
            else None
        )

        if person is not None:
            app.db.Delete(person)

        return redirect("/chores/overview")

    @app.route("/chores/edit", methods=["GET", "POST"])
    def edit_chore():
        chore_id = request.args.get("id", type=int)
        if not chore_id:
            return 'chore not found', 404
        chore = helpers.get_current_user_chore(chore_id)

        if chore is None:
            print('Chore not found', 'danger')
            return redirect("/chores/overview")

        print('request.form=', request.form)
        if request.method == "POST":
            for key in [
                "name",
                "kind",
                "schedule_for",
                "repeat_interval",
                "repeat_time",
                "repeat_units",
                "assignment_mode",
                "reward"
            ]:
                if key in request.form:
                    if key in ['reward']:
                        chore[key] = int(request.form.get(key, 0) or 0)
                    else:
                        chore[key] = request.form.get(key)

            if "repeat_time_of_day" in request.form:
                chore.Set(
                    "repeat_time_of_day",
                    request.form.getlist("repeat_time_of_day"),
                )

            chore.Set("repeat_day_of_week", request.form.getlist("repeat_day_of_week"))

            if "tags" in request.form:
                tags = request.form.get("tags", "").split(",")
                # make sure the tags contain text
                tags = [t.strip() for t in tags]
                new_tags = []
                for tag in tags:
                    if tag:
                        new_tags.append(tag)
                chore.Set('tags', new_tags)

            if "repeat_every_number_of" in request.form:
                chore["repeat_every_number_of"] = request.form.get(
                    "repeat_every_number_of", type=int
                )

            if "enabled" in request.form:
                chore['enabled'] = request.form.get("enabled") == 'on'

            chore.refresh_scheduled_job(delete_old=True)
            return jsonify(chore.ui_safe())

        return render_template(
            "chores/edit_chore.html",
            chore=chore,
            user=app.get_current_user(),
            persons=helpers.get_current_user_persons(),
            get_user_local_dt_from_utc=get_user_local_dt_from_utc,
        )

    @app.route("/chores/delete", methods=["POST"])
    def delete_chore():
        chore_id = request.args.get("id", type=int)
        user = app.get_current_user()
        chore = (
            app.db.FindOne(Chore, id=chore_id, owner_id=user["id"])
            if chore_id is not None and user
            else None
        )

        if chore is not None:
            app.db.Delete(chore)

        return redirect("/chores/overview")

    @app.route("/chores/overview")
    def overview():
        user = app.get_current_user()
        if not user:
            return redirect('/dashboard')

        user.log_interaction()
        return render_template(
            "chores/overview.html",
            persons=helpers.get_current_user_persons(),
            chores=helpers.get_current_user_chores(),
            now=datetime.datetime.now(datetime.timezone.utc),
            get_user_local_dt_from_utc=get_user_local_dt_from_utc,
            user=app.get_current_user(),
        )

    @app.route("/chores/explainer")
    def chores_explainer():
        user = app.get_current_user()
        if not user:
            return redirect("/dashboard")
        return render_template("chores/explainer.html")

    @app.route("/chores/tags")
    def tag_manager():
        user = app.get_current_user()
        if not user:
            return redirect("/dashboard")
        tags = sorted(helpers.get_all_user_tags())
        scheduled_tag_jobs = []
        stored_job_ids = user.Get("scheduled_tag_jobs", []) or []
        valid_job_ids = []
        now_local = get_user_local_dt_from_utc(
            datetime.datetime.now(datetime.timezone.utc), user
        )
        for job_id in stored_job_ids:
            job = app.jobs.GetJob(job_id)
            if job is None:
                continue
            valid_job_ids.append(job_id)
            scheduled_dt = get_user_local_dt_from_utc(job["dt"], user)
            scheduled_tag_jobs.append(
                {
                    "id": job_id,
                    "tag_name": job.get("tag_name", ""),
                    "enabled": job.get("enabled", False),
                    "dt": scheduled_dt,
                    "is_past": scheduled_dt < now_local,
                }
            )
        if valid_job_ids != stored_job_ids:
            user.Set("scheduled_tag_jobs", valid_job_ids)
        scheduled_tag_jobs.sort(key=lambda job: job["dt"], reverse=True)

        return render_template(
            "chores/tag_manager.html",
            tags=tags,
            scheduled_tag_jobs=scheduled_tag_jobs,
            timezone=user.get("timezone") or "UTC",
            user=user,
        )

    @app.route("/chores/tags/toggle", methods=["POST"])
    def toggle_tag():
        user = app.get_current_user()
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Expected a JSON object"}), 400

        tag_name = payload.get("tag_name")
        enabled = payload.get("enabled")
        if (
            not isinstance(tag_name, str)
            or not tag_name.strip()
            or not isinstance(enabled, bool)
        ):
            return jsonify({"error": "A tag name and enabled state are required"}), 400

        if tag_name not in helpers.get_all_user_tags():
            return jsonify({"error": "Tag not found"}), 404

        _set_tag_enabled(user, tag_name, enabled)

        return jsonify({"tag_name": tag_name, "enabled": enabled})

    @app.route("/chore/tags/schedule", methods=["POST"])
    def schedule_tag_update():
        user = app.get_current_user()
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Expected a JSON object"}), 400

        tag_name = payload.get("tag_name")
        enabled = payload.get("enabled")
        scheduled_at = payload.get("scheduled_at")
        if (
            not isinstance(tag_name, str)
            or not tag_name.strip()
            or not isinstance(enabled, bool)
            or not isinstance(scheduled_at, str)
        ):
            return (
                jsonify(
                    {"error": "A tag name, enabled state, and schedule time are required"}
                ),
                400,
            )
        if tag_name not in helpers.get_all_user_tags():
            return jsonify({"error": "Tag not found"}), 404

        try:
            local_dt = datetime.datetime.fromisoformat(scheduled_at)
            scheduled_dt_utc = (
                get_utc_from_users_time(local_dt, user)
                if local_dt.tzinfo is None
                else local_dt.astimezone(datetime.timezone.utc)
            )
        except (ValueError, pytz.UnknownTimeZoneError, pytz.NonExistentTimeError) as error:
            return jsonify({"error": f"Invalid schedule time: {error}"}), 400

        if scheduled_dt_utc <= datetime.datetime.now(datetime.timezone.utc):
            return jsonify({"error": "Schedule time must be in the future"}), 400

        job = app.jobs.ScheduleJob(
            dt=scheduled_dt_utc,
            func=run_scheduled_tag_update,
            kwargs={
                "user_id": user["id"],
                "tag_name": tag_name,
                "enabled": enabled,
            },
            name=f"Schedule tag '{tag_name}' to {'enable' if enabled else 'disable'}",
        )
        job['tag_name'] = tag_name
        job['enabled'] = enabled
        user.Append("scheduled_tag_jobs", job["id"], allowDuplicates=False)

        return jsonify(
            {
                "job_id": job["id"],
                "tag_name": tag_name,
                "enabled": enabled,
                "scheduled_at": scheduled_dt_utc.isoformat(),
            }
        )

    @app.route("/chore/tags/delete_schedule", methods=["POST"])
    def delete_scheduled_tag_update():
        user = app.get_current_user()
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        payload = request.get_json(silent=True)
        job_id = payload.get("job_id") if isinstance(payload, dict) else None
        if isinstance(job_id, bool) or not isinstance(job_id, int):
            return jsonify({"error": "A valid job_id is required"}), 400

        scheduled_job_ids = user.Get("scheduled_tag_jobs", []) or []
        if job_id not in scheduled_job_ids:
            return jsonify({"error": "Scheduled tag job not found"}), 404

        job = app.jobs.GetJob(job_id)
        if job is not None:
            job.Delete()
        user.Remove("scheduled_tag_jobs", job_id, removeAll=True)

        return jsonify({"deleted": True, "job_id": job_id})

    @app.route('/chores/settings', methods=["GET", "POST"])
    def chores_settings():
        user = app.get_current_user()
        if not user:
            return redirect('/dashboard')
        
        if request.method == "POST":
            reward_every_x_chores_enabled = (
                request.form.get("reward_stickers_every_x_chores_enabled") == "on"
            )
            if reward_every_x_chores_enabled:
                try:
                    reward_interval = int(
                        request.form.get(
                            "reward_one_sticker_per_x_chores_completed", ""
                        )
                    )
                except (TypeError, ValueError):
                    return jsonify({
                        "error": "The sticker reward interval must be a positive whole number."
                    }), 400
                if reward_interval < 1:
                    return jsonify({
                        "error": "The sticker reward interval must be a positive whole number."
                    }), 400
            else:
                reward_interval = 0

            print('request.form=', request.form)
            should_refresh_chores = False
            for key in ['morning_time', 'afternoon_time', 'evening_time']:
                if key in request.form:
                    user.SetItem(
                        'chore_settings',
                        key,
                        # convert the string from the form into a datetime.time object
                        datetime.datetime.strptime(request.form.get(key, ''), "%H:%M").time().isoformat()
                        # datetime.datetime.now().time().isoformat()
                    )
                    should_refresh_chores = True

            timezone = request.form.get("timezone")
            if timezone in pytz.all_timezones:
                user['timezone'] = timezone

            user['enable_daylight_savings'] = (
                    request.form.get("enable_daylight_savings") == "on"
            )
            user["enable_sticker_rewards"] = (
                request.form.get("enable_sticker_rewards") == "on"
            )
            user["enable_sticker_reward_when_chores_done"] = (
                request.form.get("enable_sticker_reward_when_chores_done") == "on"
            )
            user["reward_one_sticker_per_x_chores_completed"] = reward_interval

            helpers.refresh_all_current_user_chores()
            print('218 update clean completed jobs')
            update_job_clear_completed_chores(user)

            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({
                    **user.get_chore_settings(),
                    "timezone": user.get("timezone", "US/Eastern"),
                    "enable_daylight_savings": user.get(
                        "enable_daylight_savings", True
                    ),
                    "enable_sticker_rewards": user["enable_sticker_rewards"],
                    "enable_sticker_reward_when_chores_done": user[
                        "enable_sticker_reward_when_chores_done"
                    ],
                    "reward_one_sticker_per_x_chores_completed": reward_interval,
                })

            return redirect("/chores/overview")

        return render_template(
            "chores/settings.html",
            settings=user.get_chore_settings(),
            timezone=user.get("timezone", "US/Eastern"),
            timezones=pytz.all_timezones,
            enable_daylight_savings=user.get("enable_daylight_savings", True),
            enable_sticker_rewards=user.get("enable_sticker_rewards", True),
            enable_sticker_reward_when_chores_done=user.get(
                "enable_sticker_reward_when_chores_done", False
            ),
            reward_one_sticker_per_x_chores_completed=user.get(
                "reward_one_sticker_per_x_chores_completed", 15
            ),
        )

    @app.route('/chores/assign', methods=['POST'])
    def chore_assign():
        chore_id = request.args.get("chore_id", type=int)
        person_id = request.args.get("person_id", type=int)
        new_state = request.json and bool(request.json.get('is_assigned', None))

        user = app.get_current_user()
        print('new_state=', new_state)
        if user and chore_id and person_id and new_state is not None:
            chore = helpers.get_current_user_chore(chore_id)
            person = helpers.get_current_user_person(person_id)
            if chore and person:
                if new_state:
                    chore.assign_to(person)
                else:
                    chore.unassign(person)

                chore.refresh_scheduled_job()
                return jsonify(chore.ui_safe())

        return 'chore or person not found', 404

    @app.route('/chores/unassign/<int:person_id>/<int:chore_id>/', methods=['POST'])
    def chore_unassign(person_id, chore_id):
        chore = helpers.get_current_user_chore(chore_id)
        if not chore :
            return 'chore not found', 404

        person = helpers.get_current_user_person(person_id)
        if not person:
            return 'person not found', 404
        
        chore.unassign(
            person
            )
        
        return jsonify(chore.ui_safe())

    @app.route('/chores/assignable', methods=['POST'])
    def chore_assignable():
        data = request.get_json(silent=True) or {}
        chore_id = data.get("chore_id")
        person_id = data.get("person_id")
        is_assignable = data.get("is_assignable")

        if chore_id is None or person_id is None or is_assignable is None:
            return 'chore or person not found', 404

        chore = helpers.get_current_user_chore(int(chore_id))
        person = helpers.get_current_user_person(int(person_id))
        if not chore or not person:
            return 'chore or person not found', 404

        if is_assignable:
            chore.Append('can_be_assigned_to', person['id'])
        else:
            chore.Remove('can_be_assigned_to', person['id'])

        chore.refresh_scheduled_job(delete_old=True)
        return jsonify(chore.ui_safe())

    @app.route('/chores/assign-now', methods=['POST'])
    def chore_assign_now():
        data = request.get_json(silent=True) or {}
        chore_id = data.get("chore_id")

        if chore_id is None or helpers.get_current_user_chore(int(chore_id)) is None:
            return jsonify({"error": "chore not found"}), 404

        updated_chore = assign_chore_to_persons(int(chore_id), debug=True)
        if updated_chore is None:
            return jsonify({"error": "chore not found"}), 404
        return jsonify(updated_chore.ui_safe())

    @app.route('/chores/refresh-job', methods=['POST'])
    def chore_refresh_job():
        data = request.get_json(silent=True) or {}
        chore_id = data.get("chore_id")

        if chore_id is None:
            return jsonify({"error": "chore not found"}), 404

        chore = helpers.get_current_user_chore(int(chore_id))
        if chore is None:
            return jsonify({"error": "chore not found"}), 404

        chore.refresh_scheduled_job()
        return jsonify(chore.ui_safe())

    @app.route('/chores/complete', methods=['POST'])
    def chore_complete():
        chore_id = request.form.get('chore_id', type=int)
        person_id = request.form.get('person_id', type=int)
        if not chore_id or not person_id:
            return 'chore or person not found', 400
        
        chore = helpers.get_current_user_chore(chore_id)
        person = helpers.get_current_user_person(person_id)

        if (
                chore is None
                or person is None
                or person['id'] not in chore.get_assigned_to_ids()
        ):
            return 'chore or person not found', 404

        user = app.get_current_user()
        is_completed = request.form.get('is_completed', 'false').lower() == 'true'
        sticker_rewarded = False
        if is_completed:
            chore.mark_incomplete_by(person['id'])
        else:
            chore.mark_completed_by(person['id'])
            if (
                user
                and user.get("enable_sticker_rewards", True) is True
                and user.get("enable_sticker_reward_when_chores_done", False) is True
                and person.get_number_of_chores_incomplete() == 0
            ):
                reward_date = datetime.datetime.now(
                    pytz.timezone(user.get("timezone") or "UTC")
                ).date().isoformat()
                if (
                    person.get("sticker_reward_last_all_chores_date")
                    != reward_date
                ):
                    person.add_sticker_credit()
                    person["sticker_reward_last_all_chores_date"] = reward_date
                    sticker_rewarded = True

        return jsonify({
            **chore.ui_safe(),
            'is_completed': not is_completed,
            'sticker_rewarded': sticker_rewarded,
            'sticker_credits': person.get('sticker_credits', 0) or 0,
        })

    @app.route('/chores/view', methods=['GET'])
    def chores_assignee_view():
        print('test284')
        return render_template(
            "chores/assignee_view.html",
            persons=helpers.get_current_user_persons(),
            chores=helpers.get_current_user_chores(),
            now=datetime.datetime.now(datetime.timezone.utc),
            ring_user=app.get_current_user()
        )

    @app.route('/chores/wall_display', methods=['GET'])
    def chores_wall_display_link():
        user = app.get_current_user()
        if not user:
            flash('You must be logged in to view the wall display.', 'danger')
            return redirect('/')

        wall_display_url = user.get_new_wall_display_url()

        qr = pyqrcode.create(wall_display_url)
        image_buffer = BytesIO()
        qr.png(image_buffer, scale=6)
        wall_display_image = base64.b64encode(image_buffer.getvalue()).decode()

        return render_template(
            "chores/wall_display_link.html",
            wall_display_url=wall_display_url,
            wall_display_image=wall_display_image,
        )

    @app.route('/chores/wall_display/explainer')
    def chores_wall_display_explainer():
        user = app.get_current_user()
        if not user:
            flash('You must be logged in to view the wall display guide.', 'danger')
            return redirect('/')

        return render_template("chores/wall_display_explainer.html")

    @app.route('/wall/<code>', methods=['GET', 'POST'])
    def chores_wall(code):
        url = f'{config.SERVER_HOST_URL}wall/{code}'
        user = app.db.FindOne(RingUser, wall_display_url=url)
        if not user:
            flash('User not found. Please try again.', 'danger')
            return redirect('/wall_display')

        if user and time.time() > float(user.get('wall_link_expires_at', 0)):
            flash('Wall Link expired.', 'danger')
            return redirect('/wall_display')

        # dont let them use the same code twice
        user['wall_link_expires_at'] = time.time()

        print('before wall user logged in')
        wall_user = user.get_wall_user()
        print('login_user(wall_user=', wall_user)
        if not wall_user:
            flash('unrecognized wall user', 'danger')
            return redirect('/wall_display')
        flask_login.login_user(wall_user, remember=True)

        return redirect('/wall_display')

    def render_chores_wall_display(template_name, include_room_cleanliness=False):
        wall_user = get_current_wall_user()
        # print('get_current_wall_user=', wall_user)
        if not wall_user:
            return render_template(
                'chores/wall_display_user_unknown.html',
            )

        ring_user = wall_user.get_ring_user()
        session.pop('person_id', None)
        template_context = {
            'ring_user': ring_user,
        }
        template_context['persons'] = helpers.get_persons(ring_user)
        template_context['chores'] = helpers.get_chores(ring_user)
        if include_room_cleanliness:
            template_context['room_devices'] = ring_user.get_devices()
            template_context['room_scores'] = ring_user.Get('last_clean_score', {}) or {}
        return render_template(template_name, **template_context)

    @app.route('/wall_display', methods=['GET'])
    def chores_wall_display():
        return render_chores_wall_display(
            'chores/wall_display/wall_display_v2.html',
            include_room_cleanliness=True,
        )
    
    @app.route('/wall_display/v1', methods=['GET'])
    def chores_wall_display_v1():
        return render_chores_wall_display('chores/wall_display/wall_display.html')
    

    @app.route('/wall_display/v2', methods=['GET'])
    def chores_wall_display_v2():
        return render_chores_wall_display(
            'chores/wall_display/wall_display_v2.html',
            include_room_cleanliness=True,
        )

    @app.route('/chores/clear_completed')
    def chores_clear_completed():
        print('chores_clear_completed called')
        user = app.get_current_user()
        if not user:
            flash('You must be logged in to clear completed chores.', 'danger')
            return redirect('/')

        clear_completed_chores(user['id'])
        flash('Completed chores have been cleared.', 'success')
        return redirect('/chores/settings')
