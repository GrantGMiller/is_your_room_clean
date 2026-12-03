from typing import cast

from flask import Flask, redirect, render_template, request
from flask_dictabase import Dictabase

from app_types import Application
from feature_chores.helpers import get_current_user_persons
from feature_chores.models import Chore


def setup(app: Application):
    app.db = cast(Dictabase, app.db)

    @app.route("/chores/wizard/start", methods=["GET", "POST"])
    def start():
        if request.method == "POST":
            kind = request.form.get("kind")
            chore_fields = {
                "name": request.form.get("name", "").strip(),
                "kind": kind,
                "enabled": True,
            }

            if kind == "one-time":
                chore_fields["schedule_for"] = request.form.get("schedule_for")
            elif kind == "repeat":
                chore_fields.update(
                    {
                        "repeat_interval": request.form.get("repeat_interval"),
                        "repeat_time": request.form.get("repeat_time"),
                        "repeat_every_number_of": request.form.get(
                            "repeat_every_number_of", type=int
                        ),
                        "repeat_units": request.form.get("repeat_units"),
                    }
                )
            print('creating new chore')
            chore = app.db.New(
                Chore,
                owner_id=app.get_current_user()["id"],
                **chore_fields
            )
            if kind == "repeat":
                chore.Set(
                    "repeat_time_of_day",
                    request.form.getlist("repeat_time_of_day"),
                )
            chore.Set('repeat_day_of_week', request.form.getlist("repeat_day_of_week"))

            return redirect(f'/chores/wizard/2/{chore["id"]}')

        return render_template(
            "chores/wizard_1.html",
        )

    @app.route("/chores/wizard/2/<new_chore_id>", methods=["GET", "POST"])
    def two(new_chore_id):
        chore = app.db.FindOne(Chore, id=int(new_chore_id))

        if request.method == "POST":
            all_people_ids = {str(person["id"]): person for person in get_current_user_persons()}
            selected_person_ids = [
                int(person_id)
                for person_id in request.form.getlist("person_ids")
                if person_id in all_people_ids
            ]
            chore.Set('can_be_assigned_to', selected_person_ids)
            chore["assignment_mode"] = request.form.get("assignment_mode")
            chore.refresh_scheduled_job(delete_old=True)
            return redirect("/chores/overview")

        return render_template(
            "chores/wizard_2.html",
            chore=chore,
            persons=app.get_all_user_persons(),
        )
