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
"""POST /csp-report: browsers' Content Security Policy reports (r2.lib.csp)."""

from pylons import app_globals as g
from pylons import request, response

from r2.controllers.tippr_base import MinimalController
from r2.lib import csp, ratelimit
from r2.lib.csrf import csrf_exempt

# a page breaking the policy in many places sends a report for each
PER_IP_PER_MINUTE = 200


class CspReportController(MinimalController):
    # browsers send these without the page's cookies or a token, and they
    # only add to a list admins read
    @csrf_exempt
    def POST_report(self):
        response.content_type = "text/plain"
        response.headers["Cache-Control"] = "no-store"
        if csp.mode() == "off":
            response.status_code = 404
            return ""
        if (request.content_length or 0) > csp.MAX_BODY:
            response.status_code = 413
            return ""
        if not g.disable_ratelimit:
            limit = ratelimit.SimpleRateLimit(
                name="csp_report_" + (request.ip or ""), seconds=60,
                limit=PER_IP_PER_MINUTE)
            if not limit.record_and_check():
                response.status_code = 429
                return ""
        csp.record(request.body[:csp.MAX_BODY])
        response.status_code = 204
        return ""
