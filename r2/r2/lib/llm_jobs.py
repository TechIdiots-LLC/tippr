# The contents of this file are subject to the Common Public Attribution
# License Version 1.0 (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# https://github.com/TechIdiots-LLC/tippr/blob/master/LICENSE.
#
# Software distributed under the License is distributed on an "AS IS" basis,
# WITHOUT WARRANTY OF ANY KIND, either express or implied. See the License for
# the specific language governing rights and limitations under the License.
#
# The Original Code is Tippr.
#
# The Initial Developer of the Original Code is TechIdiots LLC.
# Copyright (c) 2026 TechIdiots LLC. All Rights Reserved.
###############################################################################
"""tippr-job-llm, every 5 minutes: the language model tasks that look at
what members did (r2.lib.llm). Each does nothing while it has no server.
It also tells the admins what waits for a moderator (r2.lib.mod_queue)."""

from pylons import app_globals as g

# the job runs every 5 minutes: it starts no model call after this, and what's
# left waits for the next run (r2.lib.llm.time_limit)
TIME_LIMIT_SECONDS = 4 * 60


def run():
    from r2.lib import llm
    with llm.time_limit(TIME_LIMIT_SECONDS):
        _run_tasks()
    # after the second look, so its note is there when an admin comes (needs
    # no model)
    try:
        from r2.lib import mod_queue
        mod_queue.alert()
    except Exception:
        g.log.exception("llm_jobs: couldn't tell the admins what's waiting")
    try:
        llm.sweep()
    except Exception:
        g.log.exception("llm_jobs: couldn't forget old calls")


def _run_tasks():
    from r2.lib import (digest, modmail_help, report_advice, second_look,
                        spam_check, support_help, vault_fit)
    for name, job in (("second_look", second_look.run),
                      ("spam", spam_check.run),
                      ("reports", report_advice.run),
                      ("support", support_help.run),
                      ("vault_fit", vault_fit.run),
                      ("modmail", modmail_help.run),
                      ("digest", digest.run)):
        try:
            counts = job()
        except Exception:
            g.log.exception("llm_jobs: %s failed", name)
            continue
        if counts:
            g.log.info("llm_jobs: %s: %s", name, counts)
