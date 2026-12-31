Usage
=====

This section covers general usage of the API.

Installing
----------

To get started, install the package using pip

.. code-block:: Bash    

  pip install pyjiit


Instantiation
-------------

.. code-block:: Python

   from pyjiit import Webportal

   w = Webportal()
   print(w)
   # Output:
   # Driver Class for JIIT Webportal

pretty self-explanatory ig

Logging in
----------

Students sign in to the portal with Google, and Google only allows that on the portal's own
site. So the sign-in happens in your browser, and a small userscript hands the session to
your program.

**Once per browser:**

1. Install a userscript manager: `Violentmonkey <https://violentmonkey.github.io/>`_ (Firefox,
   Edge, Chromium) or `Tampermonkey <https://www.tampermonkey.net/>`_.
2. In Chrome and other Chromium browsers, open the manager's page under ``chrome://extensions``
   and turn on *Allow User Scripts* (in older versions, *Developer mode*).
3. Open `pyjiit-login.user.js
   <https://raw.githubusercontent.com/codelif/pyjiit/main/userscript/pyjiit-login.user.js>`_
   and confirm the installation.

**Then, in your program:**

.. code-block:: Python

  from pyjiit import Webportal

  w = Webportal()
  w.google_login()
  print(w.session.clientid)

  # Output:
  # JAYPEE

:code:`google_login` opens a page in your default browser and waits for you to sign in, for
3 minutes unless you pass another ``timeout``. The first time, click *Continue with Google* and
choose your college account. After that it's usually silent: the page opens, signs in and
closes by itself.

It raises :code:`LoginError` if no sign-in arrives in time. The browser that opens must be the
one with the userscript; on Linux, ``xdg-settings get default-web-browser`` shows which it is,
and the ``BROWSER`` environment variable overrides it for one program, e.g.
``BROWSER=firefox python my_program.py``. The browser has to run on the same computer as your
program.

When the session expires
~~~~~~~~~~~~~~~~~~~~~~~~

A session lasts about 2 hours. After that, calls raise :code:`SessionExpired`; sign in again on
the same object:

.. code-block:: Python

  from pyjiit.exceptions import SessionExpired

  try:
      meta = w.get_attendance_meta()
  except SessionExpired:
      w.google_login()
      meta = w.get_attendance_meta()

Google asks for a click instead of signing in silently if

- you are signed out of Google in that browser, or haven't signed in this way before,
- the last silent sign-in was less than about 10 minutes ago,
- third-party sign-in or third-party cookies are blocked. Firefox and Brave do this by default,
  so you may need the click every time there,
- you chose *Use a different account*, or the portal refused the last one.

The button is always on the page, so in those cases it's one click.

The session is only kept in memory. Treat it like a password: whoever has it can use your portal
account until it expires.

Without the userscript
~~~~~~~~~~~~~~~~~~~~~~

You can also copy the session by hand, from any browser:

1. Open the `portal <https://webportal.jiit.ac.in:6011/studentportal/>`_, then the developer
   tools (F12), and select *Network*.
2. Sign in with Google.
3. Select the ``generate-token-google-signin`` request (the ``POST``), and copy its *Response*.
4. Save it to a file and load it:

.. code-block:: Python

  from pathlib import Path
  from pyjiit import Webportal

  w = Webportal.from_login_response(Path("login.json").read_text())

Delete the file afterwards.

Captcha login
~~~~~~~~~~~~~

:code:`student_login`, which takes a username, password and captcha, no longer works for
students.


Saving a session
----------------

.. code-block:: Python

  import json
  from pyjiit import Webportal
  from pyjiit.wrapper import WebportalSession

  # after logging in
  saved = json.dumps(w.session.to_dict())

  # later, without logging in again
  w = Webportal(session=WebportalSession.from_dict(json.loads(saved)))

.. warning::

   A saved session is a credential: anyone who has it can use your account until it expires.
   Keep it in your system's keyring or in a file only you can read, and never commit or share it.

A restored session still expires. When a call raises :code:`SessionExpired`, log in again.


Changing the password
---------------------

.. code-block:: Python

  # instantiate w = Webportal() and login before this

  w.set_password("password", "password_strong")

As usual we login and use the required method


Getting the attendance
----------------------

.. code-block:: Python

  # instantiate w = Webportal() and login before this
  
  meta = w.get_attendance_meta()
  header = meta.latest_header()
  sem = meta.latest_semester()

  print(w.get_attendance(header, sem))

  # Output:
  # {'currentSem': '1',
  #  'studentattendancelist': [{'LTpercantage': 83.3,
  #                           'Lpercentage': 92.9,
  #                           'Lprepercentage': 0.0,
  #                           'Lpretotalclass': 0.0,
  #                           'Lpretotalpres': 0.0,
  #                           'Lsubjectcomponentcode': 'L',
  #                           'Lsubjectcomponentid': 'JISCP19050000001',
  # ...
  # ...
  # ... many rows
  # }

You first get the metadata for the attendance which contains headers (courseid, etc) and semesters.
:code:`get_attendance_meta()` returns an instance of :code:`AttendanceMeta` object which contains a list of available headers and semester.

The methods :code:`latest_header()` and :code:`latest_semester()` are self-explanatory.

You can choose any other header and semester from the lists :code:`AttendanceMeta.headers` and :code:`AttendanceMeta.semesters`. 

.. note::

   Please note that the call to :code:`get_attendance` may take over 10 seconds to complete. This wait is from the server so nothing we can do, sadly ;( 



Getting Subject detail
----------------------

.. code-block:: Python

  # instantiate w = Webportal() and login before this

  semesters = w.get_registered_semesters()
  sem = semesters[0] # get latest sem

  reg = w.get_registered_subjects_and_faculties(sem)
  print(*reg.subjects, sep="\n")
  
  # Output:
  # RegisteredSubject(employee_name='Teacher name', employee_code='SomeCode', minor_subject='N', remarks='REG', stytype='REG', credits=4.0, subject_code='15B11CI111', subject_component_code='T', subject_desc='SOFTWARE DEVELOPMENT FUNDAMENTALS-1', subject_id='150046', audtsubject='N')
  # ...
  # ... more rows

  print(reg.total_credits)

  # Output:
  22.5

We first get semester list and call the method with semester of choice.

The method :code:`get_registered_subjects_and_faculties` returns an instance of :code:`Registrations` class. 

Reading marks
-------------

After logging in, pass the PDF bytes from ``download_marks`` to ``parse_marks``.
You can also read a saved PDF without making another portal request.

.. code-block:: python

   from pyjiit.marks import parse_marks

   semester = w.get_semesters_for_marks()[0]
   report = parse_marks(w.download_marks(semester))
   for subject in report.subjects:
       for score in subject.scores:
           print(subject.code, score.event, score.marks, score.weighted)

Each event has separate marks and weightage. For example, an absent student
can have ``{'type': 'absent'}`` for marks and
``{'type': 'value', 'obtained': 0.0, 'max': 20.0}`` for weightage.
A dash is ``{'type': 'na'}``, a blank cell is ``None``, and other text is
kept under ``raw`` with type ``other``.
If the report only lists marks, ``score.weighted`` is ``None``.

If the portal reports no data, ``report.events`` and ``report.subjects`` are empty.
An unreadable or unrelated PDF raises ``ValueError``.

Exception Handling
------------------

There several exceptions that might be raised during the use of the API. One such exception is :code:`NotLoggedIn`, which is raised when you try to call a method on :code:`Webportal`, which needs you to be logged in. Like calling :code:`get_student_bank_info` before :code:`google_login`.


There are many more uses of the API, refer to next section for full API reference.
