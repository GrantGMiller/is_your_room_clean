import requests
import config

resp = requests.get('http://localhost:3888/api/chores/persons', headers={'X-API-KEY': config.SELFAPIKEY})
print('resp.text=', resp.json())