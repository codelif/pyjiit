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

.. code-block:: Python

  from pyjiit import Webportal
  from pyjiit.default import CAPTCHA


  w = Webportal()
  s = w.student_login("username", "password", CAPTCHA)
  print(w.session.clientid)

  # Output:
  # JAYPEE


This calls the :code:`student_login` method with username, password and CAPTCHA

The login method needs the Captcha object as well to defend against bots.
But in practice, the captcha is not really tied to any state with your IP, so you can send any prefilled captcha and woohoo!!

So there is a premade CAPTCHA object in :code:`pyjiit.default`, which can be used while logging in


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

  from pyjiit import Webportal
  from pyjiit.default import CAPTCHA


  w = Webportal()
  w.student_login("username", "password", CAPTCHA)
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

There several exceptions that might be raised during the use of the API. One such exception is :code:`NotLoggedIn`, which is raised when you try to call a method on :code:`Webportal`, which needs authorization (student_login). Like calling :code:`get_student_bank_info` before :code:`student_login` is first called.


There are many more uses of the API, refer to next section for full API reference.
