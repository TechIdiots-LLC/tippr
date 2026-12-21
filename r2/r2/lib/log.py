# The contents of this file are subject to the Common Public Attribution
# License Version 1.0. (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# http://code.reddit.com/LICENSE. The License is based on the Mozilla Public
# License Version 1.1, but Sections 14 and 15 have been added to cover use of
# software over a computer network and provide for limited attribution for the
# Original Developer. In addition, Exhibit A has been modified to be consistent
# with Exhibit B.
#
# Software distributed under the License is distributed on an "AS IS" basis,
# WITHOUT WARRANTY OF ANY KIND, either express or implied. See the License for
# the specific language governing rights and limitations under the License.
#
# The Original Code is reddit.
#
# The Original Developer is the Initial Developer.  The Initial Developer of
# the Original Code is reddit Inc.
#
# All portions of the code written by reddit are Copyright (c) 2006-2015 reddit
# Inc. All Rights Reserved.
# 
# Portions created by TechIdiots LLC (Tippr) are Copyright (c) 2026
# TechIdiots LLC. All Rights Reserved.
###############################################################################

import logging

import sentry_sdk
from pylons import app_globals as g
from pylons import request
from pylons import tmpl_context as c

# whether init_sentry found a DSN
SENTRY_ENABLED = False

# request headers sent with an error (no cookies or authorization)
HEADER_ALLOWLIST = (
    "user-agent",
    "host",
    "accept",
    "accept-encoding",
    "accept-language",
)


def get_operational_exceptions():
    import _pylibmc
    import cassandra
    import cassandra.cluster
    import sqlalchemy.exc

    import r2.lib.cache
    import r2.lib.db.thing
    import r2.lib.lock

    return (
        SystemExit,  # gunicorn is shutting us down
        _pylibmc.MemcachedError,
        r2.lib.db.thing.NotFound,
        r2.lib.lock.TimeoutExpired,
        sqlalchemy.exc.OperationalError,
        sqlalchemy.exc.IntegrityError,
        # Cassandra unreachable or overloaded
        cassandra.cluster.NoHostAvailable,
        cassandra.OperationTimedOut,
        cassandra.Unavailable,
        cassandra.Timeout,
    )


def _before_send(event, hint):
    """Drop outages (memcached, Cassandra, PostgreSQL down): they're
    the journal's and the server monitoring's, not Sentry's."""
    exc_info = hint.get("exc_info")
    if exc_info and issubclass(exc_info[0], get_operational_exceptions()):
        return None
    return event


def init_sentry(config, release=None):
    """Report errors to Sentry when sentry.dsn is set: the web app's
    unhandled errors (report_exception) and tippr-run's uncaught ones.

    Takes the sentry.* settings baseplate's services use (sentry.dsn,
    sentry.environment, sentry.sample_rate, sentry.ignore_errors).
    Stack frames' local variables, cookies and IP addresses aren't sent.
    """
    global SENTRY_ENABLED
    if not config.get("sentry.dsn"):
        return

    from baseplate.observers.sentry import init_sentry_client_from_config
    from sentry_sdk.integrations.logging import LoggingIntegration

    raw = {k: v for k, v in config.items() if k.startswith("sentry.")}
    init_sentry_client_from_config(
        raw,
        release=release,
        before_send=_before_send,
        send_default_pii=False,
        # log records become breadcrumbs, not events of their own: an
        # unhandled error is logged and then reported
        integrations=[LoggingIntegration(event_level=None)],
    )
    SENTRY_ENABLED = True


def _request_context():
    headers = {
        k: v for k, v in request.headers.items()
        if k.lower() in HEADER_ALLOWLIST
    }
    return {
        "url": request.path,
        "method": request.method,
        "headers": headers,
    }


def report_exception(exc):
    """Send an unhandled web request error to Sentry, if it's set up.
    Never raises."""
    if not SENTRY_ENABLED:
        return
    try:
        with sentry_sdk.new_scope() as scope:
            routes_dict = request.environ.get("pylons.routes_dict", {})
            scope.transaction = "{}.{}".format(
                routes_dict.get("controller", "unknown"),
                routes_dict.get("action", "unknown"),
            )
            scope.set_context("request", _request_context())
            scope.set_tag("render_style", c.render_style)
            scope.set_tag("language", c.lang)
            if "app" in request.GET:
                scope.set_tag("app", request.GET["app"])
            if c.site:
                scope.set_tag("vault", c.site.name)
            if c.user_is_loggedin:
                scope.set_user({"id": c.user._id36})
            if c.oauth2_client:
                scope.set_tag("oauth_client_id", c.oauth2_client._id)
            for repo, commit_hash in g.versions.items():
                scope.set_tag("version." + repo, commit_hash[:7])
            sentry_sdk.capture_exception(exc)
    except Exception:
        logging.getLogger(__name__).exception("couldn't report to Sentry")


def write_error_summary(error):
    """Log a single-line summary of the error for easy log grepping."""
    fullpath = request.environ.get('FULLPATH', request.path)
    uid = c.user._id if c.user_is_loggedin else '-'
    g.log.error("E: %s U: %s FP: %s", error, uid, fullpath)

