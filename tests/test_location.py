"""'Use my location': the delivery spot for the ETA. The browser gives the position, the profile
save checks it is in the chosen city, and the exact spot is never sent back."""
import uuid
from pathlib import Path

import httpx
import pytest

from app import auth, rules, service
from app.db import Restaurant, User, session

STATIC = Path(__file__).parent.parent / "app" / "static"
FULL = {"diet": "nonveg", "allergens": [], "city": "Mumbai", "budget": 800, "address": "12 MG Road"}


@pytest.fixture
def user():
    token = auth.create_user(dict(diet="nonveg", allergens=[], city="Mumbai", budget=800),
                             email=f"{uuid.uuid4().hex}@example.com", password="password123")
    return auth.user_id_for(f"Bearer {token}"), {"Authorization": f"Bearer {token}"}


def a_mumbai_restaurant():
    with session() as s:
        r = s.query(Restaurant).filter(Restaurant.city == "Mumbai").order_by(Restaurant.id).first()
        return r.id, r.lat, r.lng


def eta_at(user_id, restaurant_id):
    """The minutes the preview would show for a 20-minute dish (same function as checkout)."""
    with session() as s:
        return service._eta(s.get(User, user_id), s.get(Restaurant, restaurant_id), 20)


def test_a_new_user_is_measured_from_the_city_centre(base_url, user):
    _, headers = user
    body = httpx.get(f"{base_url}/api/profile", headers=headers).json()
    assert body["own_location"] is False
    assert "lat" not in body and "lng" not in body  # the exact spot is never sent back


def test_my_location_changes_the_delivery_time(base_url, user):
    user_id, headers = user
    restaurant_id, lat, lng = a_mumbai_restaurant()
    from_centre = eta_at(user_id, restaurant_id)
    response = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"lat": lat, "lng": lng})
    assert response.status_code == 200 and response.json()["own_location"] is True
    next_door = eta_at(user_id, restaurant_id)
    assert next_door < from_centre  # living next to the restaurant is quicker than the city centre
    assert "lat" not in response.json()


def test_saving_without_a_location_keeps_mine(base_url, user):
    user_id, headers = user
    restaurant_id, lat, lng = a_mumbai_restaurant()
    httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"lat": lat, "lng": lng})
    before = eta_at(user_id, restaurant_id)
    body = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"budget": 900}).json()
    assert body["own_location"] is True and eta_at(user_id, restaurant_id) == before


def test_use_city_centre_goes_back(base_url, user):
    user_id, headers = user
    restaurant_id, lat, lng = a_mumbai_restaurant()
    from_centre = eta_at(user_id, restaurant_id)
    httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"lat": lat, "lng": lng})
    body = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"use_city_centre": True}).json()
    assert body["own_location"] is False and eta_at(user_id, restaurant_id) == from_centre


def test_a_new_city_starts_at_its_centre(base_url, user):
    _, headers = user
    _, lat, lng = a_mumbai_restaurant()
    httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"lat": lat, "lng": lng})
    body = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"city": "Bengaluru"}).json()
    assert body["city"] == "Bengaluru" and body["own_location"] is False


@pytest.mark.parametrize("spot,code", [
    ({"lat": 12.97, "lng": 77.59}, "LOCATION_OUTSIDE_CITY"),  # Bengaluru while the city is Mumbai
    ({"lat": 19.07}, "BAD_LOCATION"),                          # only one of the two numbers
])
def test_a_bad_location_is_refused_and_nothing_changes(base_url, user, spot, code):
    user_id, headers = user
    before = service.get_profile(user_id)
    response = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | spot)
    assert response.status_code == 422 and response.json()["code"] == code
    assert service.get_profile(user_id) == before


def test_impossible_numbers_are_refused(base_url, user):
    _, headers = user
    response = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"lat": 200, "lng": 0})
    assert response.status_code == 422


def test_the_city_radius_is_a_rule():
    assert rules.CITY_RADIUS_KM == 50


def test_the_page_asks_the_browser_and_sends_the_spot_only_on_save():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    form = html[html.index('<form id="profile-form"'):html.index("</form>", html.index('<form id="profile-form"'))]
    assert 'id="area-pick"' in form and 'id="use-location"' in form and 'id="location-note"' in form
    assert "navigator.geolocation.getCurrentPosition(" in app
    assert "toFixed(3)" in app  # rounded to about 100 m
    assert '{ ...readProfile(form), ...locationFields() }' in app
    fields = app[app.index("function locationFields() {"):]
    assert 'if (picked === "own") return newLocation || {};' in fields
    assert 'if (picked === "") return { use_city_centre: true };' in fields
    assert "return { area: picked };" in fields
    assert "textContent" in app and "innerHTML" not in app


def test_too_far_says_how_far_and_the_page_drops_the_spot(base_url, user):
    _, headers = user
    # Siddipet is about 100 km from Hyderabad's centre
    response = httpx.put(f"{base_url}/api/profile", headers=headers,
                         json=FULL | {"city": "Hyderabad", "lat": 18.10, "lng": 78.85})
    body = response.json()
    assert body["code"] == "LOCATION_OUTSIDE_CITY"
    assert "km from the centre of Hyderabad" in body["message"] and "within 50 km" in body["message"]
    again = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"city": "Hyderabad"})
    assert again.status_code == 200 and again.json()["own_location"] is False  # the rest saves without it
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "error.code = data.code;" in app
    handler = app[app.index('if (error.code === "LOCATION_OUTSIDE_CITY") {'):]
    assert handler.index("newLocation = null;") < handler.index("}")


def test_every_area_is_inside_its_city():
    with session() as s:
        for city, areas in rules.AREAS.items():
            centre = auth.city_centre(s, city)
            for name, spot in areas.items():
                assert rules.distance_km(*spot, *centre) < rules.CITY_RADIUS_KM, (city, name)


def test_the_form_gets_the_areas_of_each_city(base_url):
    areas = httpx.get(f"{base_url}/api/options").json()["areas"]
    assert set(areas) == set(rules.AREAS) and "Banjara Hills" in areas["Hyderabad"]


def test_picking_an_area_changes_the_delivery_time_and_is_remembered(base_url, user):
    user_id, headers = user
    restaurant_id, _, _ = a_mumbai_restaurant()
    from_centre = eta_at(user_id, restaurant_id)
    body = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"area": "Borivali"}).json()
    assert body["area"] == "Borivali" and body["own_location"] is False and "lat" not in body
    assert eta_at(user_id, restaurant_id) != from_centre
    assert httpx.get(f"{base_url}/api/profile", headers=headers).json()["area"] == "Borivali"
    kept = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | {"budget": 900}).json()
    assert kept["area"] == "Borivali"  # nothing sent: the saved spot stays


@pytest.mark.parametrize("change,code", [
    ({"area": "Gachibowli"}, "UNKNOWN_AREA"),                       # a Hyderabad area while the city is Mumbai
    ({"area": "Bandra", "lat": 19.06, "lng": 72.84}, "BAD_LOCATION"),  # both at once
])
def test_a_wrong_area_is_refused(base_url, user, change, code):
    user_id, headers = user
    before = service.get_profile(user_id)
    response = httpx.put(f"{base_url}/api/profile", headers=headers, json=FULL | change)
    assert response.status_code == 422 and response.json()["code"] == code
    assert service.get_profile(user_id) == before


def test_typing_an_address_with_an_area_picks_it():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    typed = app[app.index('if (event.target.name !== "address") return;'):]
    assert "typed.includes(name.toLowerCase())" in typed
    assert '$("area-pick").value = area;' in typed
