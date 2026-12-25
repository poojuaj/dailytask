# Daily Task Board

## Run it
1. Install Python 3.10 or newer.
2. Open a terminal in this folder and run:

       pip install -r requirements.txt
       streamlit run app.py

3. The browser opens at http://localhost:8501. Choose **Admin login**:
   username `admin`, password `admin`. Change the password under Settings before other people can open the app.

## Daily use
- **Admin**: Team > Create a login (you choose the username and password) and send it to the employee.
  Tasks > Add task gives them work. Overview shows overdue work and each person's last update.
- **Employee**: chooses **Employee login**, fills in name, employee ID and designation once, then
  updates tasks with Start, Complete or Update (status, finish date and time, and a note).

Employees can filter their page by task name, by who assigned the task, and by due date (with a calendar).

Order in each column: tasks added today come first (latest on top), then tasks updated today, then the rest.
Colours: red = overdue, amber = due today, green = completed.

## Badges and leaderboard
- Complete a task before its due time: 1 badge earned. A task goes past its due time: 1 badge lost, once per task.
- Completing a late task earns nothing. The count never goes below 0. Reopening a task takes its badge back.
- If the admin gives an overdue task more time, or deletes it, the lost badge is returned.
- "Star of today" is whoever earned the most badges today.

## Reports
Tasks page: filter by person, due date or overdue, then download exactly those tasks. Overview: download everything.
The Excel file has a Tasks sheet and a People sheet.

## Robot, countdown and notifications
The robot at the top counts down to the next task due within 24 hours. When the time runs out it turns red,
shows a pop-up, plays a sound and sends a desktop notification. Press **Turn on desktop notifications** once
in each browser. The app must be open in a browser tab (it can be in the background).
Browsers allow desktop notifications only on `localhost` or an `https://` address. On an address like
`http://192.168.1.5:8501` people still get the robot, pop-up and sound.

While anything is overdue, a little robot badge with the count stays in the corner. Click it for the list.

## Theme
Settings > Theme: upload a JPG, PNG or WebP picture. It becomes the background for everyone, including the
sign-in screen. Open pages change within about 30 seconds. The same place turns Christmas snow on or off.

## WhatsApp and SMS
These are switched off: no screens, no buttons and nothing is sent. To bring them back, set `MESSAGES = True`
near the top of `app.py` and restart the app. The setup steps then show on the Messages page.

## Your data
Everything is saved in `tasks.db` next to `app.py`. The theme picture is in the `static` folder.
Back up by copying both while the app is stopped.
To keep data from the first version, copy its `tasks.db` into this folder; its logins stay valid.
Hosts that reset their disk (such as Streamlit Community Cloud) will lose the file.

Time zone: change `TIMEZONE` near the top of `app.py` (default is India).
