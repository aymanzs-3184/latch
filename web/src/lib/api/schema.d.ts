export interface paths {
    "/healthz": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Healthz */
        get: operations["healthz"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/comparisons": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Compare Leases
         * @description Compare old/new files in memory; never creates a case, cookie, job or database row.
         */
        post: operations["compare_leases"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/comparisons/risk": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Compare Risk
         * @description 404 unless both checks are in the caller's case (never 403).
         */
        get: operations["compare_risk"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Create Document */
        post: operations["create_document"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents/{document_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        /** Delete Document */
        delete: operations["delete_document"];
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/documents/{document_id}/checks": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Start Check */
        post: operations["start_check"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/jobs/{job_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Job */
        get: operations["get_job"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/jobs/{job_id}/answers": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Post Answers */
        post: operations["post_answers"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/jobs/{job_id}/review": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Review */
        get: operations["get_review"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/reports/{determination_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get Report */
        get: operations["get_report"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /** AnswersRequest */
        AnswersRequest: {
            /** Answers */
            answers: {
                [key: string]: string | null;
            };
        };
        /**
         * BBox
         * @description Normalised [0,1] page coordinates, origin top-left.
         */
        BBox: {
            /** Page */
            page: number;
            /** X0 */
            x0: number;
            /** X1 */
            x1: number;
            /** Y0 */
            y0: number;
            /** Y1 */
            y1: number;
        };
        /** Change */
        Change: {
            /**
             * Kind
             * @enum {string}
             */
            kind: "added" | "removed" | "modified" | "unchanged";
            /**
             * Moved
             * @default false
             */
            moved: boolean;
            new?: components["schemas"]["Section"] | null;
            /**
             * New Spans
             * @default []
             */
            new_spans: components["schemas"]["TextSpan"][];
            old?: components["schemas"]["Section"] | null;
            /**
             * Old Spans
             * @default []
             */
            old_spans: components["schemas"]["TextSpan"][];
        };
        /** ComparisonFile */
        ComparisonFile: {
            /**
             * Content Type
             * @enum {string}
             */
            content_type: "application/pdf" | "application/vnd.openxmlformats-officedocument.wordprocessingml.document" | "image/jpeg" | "image/png";
            /** Data Base64 */
            data_base64: string;
            /** Filename */
            filename: string;
        };
        /** ComparisonRequest */
        ComparisonRequest: {
            new: components["schemas"]["ComparisonFile"];
            old: components["schemas"]["ComparisonFile"];
        };
        /** ComparisonResult */
        ComparisonResult: {
            /** Changes */
            changes: components["schemas"]["Change"][];
            /** Counts */
            counts: {
                [key: string]: number;
            };
            /** Extracted Text Changed */
            extracted_text_changed: boolean;
            /**
             * Matching Method
             * @default local-semantic
             * @constant
             */
            matching_method: "local-semantic";
            /** Model Revision */
            model_revision: string;
            new: components["schemas"]["DocumentSummary"];
            /** New Text Spans */
            new_text_spans: components["schemas"]["TextSpan"][];
            old: components["schemas"]["DocumentSummary"];
            /** Old Text Spans */
            old_text_spans: components["schemas"]["TextSpan"][];
            /**
             * Warnings
             * @default []
             */
            warnings: string[];
        };
        /** CreateDocumentRequest */
        CreateDocumentRequest: {
            /**
             * Content Type
             * @enum {string}
             */
            content_type: "application/pdf" | "image/jpeg" | "image/png" | "image/heic" | "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
            /** Filename */
            filename: string;
            /** Size Bytes */
            size_bytes: number;
        };
        /** CreateDocumentResponse */
        CreateDocumentResponse: {
            /**
             * Document Id
             * Format: uuid
             */
            document_id: string;
            upload: components["schemas"]["PresignedUpload"];
        };
        /** DocumentSummary */
        DocumentSummary: {
            /** Filename */
            filename: string;
            /**
             * Ocr Pages
             * @default []
             */
            ocr_pages: number[];
            /** Pages */
            pages: number;
            /** Sections */
            sections: number;
        };
        /**
         * FieldKind
         * @enum {string}
         */
        FieldKind: "money" | "date" | "enum" | "duration";
        /**
         * FieldName
         * @enum {string}
         */
        FieldName: "rent_amount" | "rent_period" | "bond_amount" | "agreement_date" | "start_date" | "end_date" | "other_security_amount" | "advance_rent_amount" | "advance_rent_period" | "bond_paid_date" | "bond_lodged_date" | "bond_lodgement" | "notice_date" | "increase_effective_date" | "increase_interval" | "increase_notice";
        /** HTTPValidationError */
        HTTPValidationError: {
            /** Detail */
            detail?: components["schemas"]["ValidationError"][];
        };
        /** Health */
        Health: {
            /** Ok */
            ok: boolean;
            /** Version */
            version: string;
        };
        /**
         * JobStatus
         * @enum {string}
         */
        JobStatus: "queued" | "running" | "needs_input" | "succeeded" | "failed";
        /** JobView */
        JobView: {
            /** Determination Id */
            determination_id?: string | null;
            /**
             * Document Id
             * Format: uuid
             */
            document_id: string;
            /** Error Code */
            error_code?: string | null;
            /**
             * Job Id
             * Format: uuid
             */
            job_id: string;
            /**
             * Poll After Ms
             * @default 1500
             */
            poll_after_ms: number;
            stage: components["schemas"]["Stage"];
            status: components["schemas"]["JobStatus"];
        };
        /**
         * Outcome
         * @enum {string}
         */
        Outcome: "compliant" | "breach" | "review" | "not_applicable" | "insufficient_data" | "not_assessed";
        /** PresignedUpload */
        PresignedUpload: {
            /**
             * Expires At
             * Format: date-time
             */
            expires_at: string;
            /** Headers */
            headers: {
                [key: string]: string;
            };
            /**
             * Method
             * @default PUT
             * @constant
             */
            method: "PUT";
            /** Url */
            url: string;
        };
        /**
         * ProblemDetail
         * @description RFC 9457, media type application/problem+json.
         */
        ProblemDetail: {
            /** Code */
            code: string;
            /** Detail */
            detail?: string | null;
            /** Status */
            status: number;
            /** Title */
            title: string;
            /**
             * Type
             * @default about:blank
             */
            type: string;
        };
        /** Referral */
        Referral: {
            /** Key */
            key: string;
            /** Name */
            name: string;
            /** Reason */
            reason: string;
            /** Url */
            url: string;
        };
        /** Report */
        Report: {
            /** Checked */
            checked: string[];
            /** Disclaimer */
            disclaimer: string;
            /**
             * Document Id
             * Format: uuid
             */
            document_id: string;
            /** Engine Version */
            engine_version: string;
            /** Headline */
            headline: string;
            /** Items */
            items: components["schemas"]["ReportItem"][];
            /**
             * Locale
             * @enum {string}
             */
            locale: "en" | "zh-Hans";
            /** Not Checked */
            not_checked: string[];
            /** Referrals */
            referrals: components["schemas"]["Referral"][];
            /** Rule Pack Sha */
            rule_pack_sha: string;
            /** Summary */
            summary: string;
            verdict: components["schemas"]["Verdict"];
        };
        /** ReportItem */
        ReportItem: {
            /** Body */
            body: string;
            /** Citation Excerpt */
            citation_excerpt?: string | null;
            /** Citation Label */
            citation_label?: string | null;
            /** Flag Id */
            flag_id: string;
            /** Next Action */
            next_action: string;
            outcome: components["schemas"]["Outcome"];
            /** Quoted Clause */
            quoted_clause?: string | null;
            severity: components["schemas"]["Severity"];
            /** Title */
            title: string;
        };
        /** ReviewField */
        ReviewField: {
            bbox: components["schemas"]["BBox"] | null;
            /** Confidence */
            confidence: number;
            kind: components["schemas"]["FieldKind"];
            name: components["schemas"]["FieldName"];
            /** Options */
            options?: string[] | null;
            /** Page Image Url */
            page_image_url: string | null;
            /** Proposed Value */
            proposed_value: string | null;
        };
        /** ReviewView */
        ReviewView: {
            /** Fields */
            fields: components["schemas"]["ReviewField"][];
            /**
             * Job Id
             * Format: uuid
             */
            job_id: string;
        };
        /**
         * RiskChange
         * @description One report item followed across versions. Items are the rule engine's and classifier's
         *     own report items; nothing here decides legality.
         */
        RiskChange: {
            /**
             * Kind
             * @enum {string}
             */
            kind: "removed" | "added" | "reduced" | "increased" | "remaining" | "unclear";
            new?: components["schemas"]["ReportItem"] | null;
            old?: components["schemas"]["ReportItem"] | null;
            /**
             * Origin
             * @enum {string}
             */
            origin: "rule" | "clause";
            /**
             * Reason
             * @enum {string}
             */
            reason: "clause_removed" | "clause_added" | "clause_reworded" | "same_wording" | "rule_assessed" | "rule_not_assessed";
        };
        /**
         * RiskComparison
         * @description Both versions' full reports, and how the update moved their flagged items.
         */
        RiskComparison: {
            added: components["schemas"]["SeverityCounts"];
            /** Changes */
            changes: components["schemas"]["RiskChange"][];
            /**
             * Direction
             * @enum {string}
             */
            direction: "improved" | "worsened" | "mixed" | "unchanged";
            new_report: components["schemas"]["Report"];
            old_report: components["schemas"]["Report"];
            removed: components["schemas"]["SeverityCounts"];
        };
        /**
         * Section
         * @description Verbatim segmented text with its one-based starting page and zero-based ordinal.
         */
        Section: {
            /** Ordinal */
            ordinal: number;
            /** Page */
            page?: number | null;
            /** Reference */
            reference?: string | null;
            /** Text */
            text: string;
        };
        /**
         * Severity
         * @enum {string}
         */
        Severity: "high" | "medium" | "low";
        /** SeverityCounts */
        SeverityCounts: {
            /**
             * High
             * @default 0
             */
            high: number;
            /**
             * Low
             * @default 0
             */
            low: number;
            /**
             * Medium
             * @default 0
             */
            medium: number;
        };
        /**
         * Stage
         * @enum {string}
         */
        Stage: "render" | "redact" | "extract" | "gate" | "classify" | "rules" | "report" | "done";
        /** StartCheckRequest */
        StartCheckRequest: {
            /**
             * Locale
             * @default en
             * @enum {string}
             */
            locale: "en" | "zh-Hans";
            /** @default {} */
            timeline: components["schemas"]["TimelineInput"];
        };
        /** TextSpan */
        TextSpan: {
            /**
             * Kind
             * @enum {string}
             */
            kind: "equal" | "delete" | "insert";
            /** Text */
            text: string;
        };
        /** TimelineInput */
        TimelineInput: {
            /** Bond Lodged Date */
            bond_lodged_date?: string | null;
            /** Bond Paid Date */
            bond_paid_date?: string | null;
            /** Increase Effective Date */
            increase_effective_date?: string | null;
            /** Notice Date */
            notice_date?: string | null;
        };
        /** ValidationError */
        ValidationError: {
            /** Context */
            ctx?: Record<string, never>;
            /** Input */
            input?: unknown;
            /** Location */
            loc: (string | number)[];
            /** Message */
            msg: string;
            /** Error Type */
            type: string;
        };
        /**
         * Verdict
         * @enum {string}
         */
        Verdict: "issues_found" | "worth_asking" | "no_issues_in_scope" | "could_not_assess";
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    healthz: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Health"];
                };
            };
        };
    };
    compare_leases: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ComparisonRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ComparisonResult"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    compare_risk: {
        parameters: {
            query: {
                /** @description determination_id of the old lease's check */
                old: string;
                /** @description determination_id of the updated lease's check */
                new: string;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RiskComparison"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    create_document: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["CreateDocumentRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CreateDocumentResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
            /** @description rate_limited (see Retry-After) */
            429: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProblemDetail"];
                };
            };
        };
    };
    delete_document: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    start_check: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                document_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["StartCheckRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["JobView"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
            /** @description rate_limited (see Retry-After) */
            429: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProblemDetail"];
                };
            };
            /** @description over_budget: daily check budget used up */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProblemDetail"];
                };
            };
        };
    };
    get_job: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["JobView"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    post_answers: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                job_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AnswersRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["JobView"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_review: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                job_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReviewView"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    get_report: {
        parameters: {
            query?: {
                locale?: "en" | "zh-Hans";
            };
            header?: never;
            path: {
                determination_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Report"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
}
