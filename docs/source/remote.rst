.. _remote:

Remote datasets with Globus Compute
===================================

AIDRIN can run its metrics on a machine you do not have to copy data off of, by
submitting the work to a `Globus Compute <https://www.globus.org/compute>`_
endpoint. Only the results travel back.

Requirements
------------

* ``pip install 'aidrin[globus]'`` on your machine.
* A running Globus Compute endpoint on the remote machine, with ``aidrin``
  installed in the endpoint's Python environment.
* The dataset already on a filesystem that endpoint can read. AIDRIN does not
  transfer data.

One-time setup
--------------

.. code-block:: bash

   aidrin remote configure --name nersc --endpoint <endpoint-uuid>

This logs in through Globus if needed (tokens are cached by
``globus-compute-sdk``), probes the endpoint, and refuses to save if the
endpoint cannot import ``aidrin.headless.api``. Add ``--local`` to write
``./.aidrin.json`` for the current project instead of ``~/.aidrin/config.json``.

Running metrics
---------------

.. code-block:: bash

   aidrin remote summarize /scratch/proj/data.csv
   aidrin remote data-quality /scratch/proj/data.csv
   aidrin remote run k-anonymity /scratch/proj/data.csv "zip,age"
   aidrin remote batch config.yaml

Every command takes the same arguments as its local counterpart and prints the
same JSON. Paths inside those arguments refer to the endpoint's filesystem —
for example ``/scratch/proj/data.csv`` above.

The one exception is ``aidrin remote batch``: ``config.yaml`` is a path on
*your* machine and is read locally, same as ``aidrin batch``. Only the
``file-path`` value written inside that config must be visible on the
endpoint.

Exit codes match the local commands: a run that fails on the endpoint prints
the error on stderr and exits 1. Unlike a local failed run, it leaves stdout
empty and does not write the ``-o`` file, so a script that reads ``-o`` after a
remote failure must handle the file being absent.

One output shape does differ. When a batch config sets ``save_images: true``,
a local run writes the image files and then strips the visualization keys from
the JSON, while a remote run keeps those keys, holding the path of each file
written on your machine.

Long-running jobs
-----------------

.. code-block:: bash

   aidrin remote run k-anonymity /scratch/data.csv "zip,age" --async
   # prints {"task_id": "..."}
   aidrin remote task <task-id>          # status
   aidrin remote task <task-id> --wait   # block for the result
   aidrin remote task <task-id> --cancel # request cancellation (see below)

``--timeout SECONDS`` caps how long a blocking run waits for its result
(default 600). It also caps the endpoint probe used by ``check`` and applies to
``task --wait``. On a timeout the task keeps running; recover it later with
``aidrin remote task <task-id> --wait``.

Globus Compute's current SDK exposes no API to cancel a task once it has been
submitted, so cancellation almost always fails. ``--cancel`` reports this
plainly, exits non-zero, and reminds you that the task is still running on
the endpoint; recover its result later with ``aidrin remote task <task-id>
--wait``. Pressing Ctrl-C during a blocking run behaves the same way: the
interrupt message tells you whether the task was actually cancelled or is
still running, and the process exits 130 either way. If an older
``globus-compute-sdk`` that does support task cancellation is installed,
``--cancel`` and Ctrl-C use it and report success normally.

Managing profiles and credentials
---------------------------------

.. code-block:: bash

   aidrin remote list                 # saved profiles, as JSON
   aidrin remote remove nersc         # delete a profile (--local for ./.aidrin.json)
   aidrin remote check                # the endpoint's aidrin and python versions
   aidrin remote login                # authenticate, if the cached tokens are gone
   aidrin remote status               # same check, reported as a status
   aidrin remote logout               # drop the cached Globus tokens

Authentication is handled entirely by ``globus-compute-sdk``, which caches
tokens under ``~/.globus_compute/`` and shares them with the
``globus-compute-endpoint`` CLI. AIDRIN stores no credentials of its own.

Choosing an endpoint
--------------------

Precedence, first match wins:

1. ``--endpoint <uuid>``
2. ``--profile <name>``
3. ``AIDRIN_GLOBUS_ENDPOINT``
4. the default profile in ``./.aidrin.json``
5. the default profile in ``~/.aidrin/config.json``

``aidrin remote`` never falls back to running locally. If no endpoint resolves,
it exits with an error.

Limitations
-----------

* Custom metrics, remedies, the agentic pipeline, ``aidrin inventory``, and ``aidrin fair`` are local-only.
* Images are off by default. Results are capped near 10 MB, so visualization
  payloads are stripped on the endpoint unless a batch config asks for images
  with ``save_images: true``.
* When you do ask for them, the images are written on your machine. The
  endpoint never writes files.
