import requests
import config

resp2 = requests.get(
    'http://localhost:3888/api/chores/persons',
    headers={'X-API-KEY': config.SELFAPIKEY},
)
print('resp2=', resp2.json())

resp = requests.post(
    'http://localhost:3888/api/chores/redeem_game_time/3',
    headers={'X-API-KEY': config.SELFAPIKEY},
                    json={'amount_of_time_to_redeem': 1},
                    )
print('resp.text=', resp.text)