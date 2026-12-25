// Made by "npm run types" from the API's schema. Do not edit.

export interface paths {
    "/api/connect/{service}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Connect */
        post: operations["connect_api_connect__service__post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/connections": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Connections */
        get: operations["connections_api_connections_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/library/read": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Read */
        post: operations["read_api_library_read_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/library": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Library */
        get: operations["library_api_library_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/library/export": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Export */
        get: operations["export_api_library_export_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/limits": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Limits */
        get: operations["limits_api_limits_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/plan": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Plan
         * @description Save the choice and tell what it means.
         */
        post: operations["plan_api_plan_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Migration */
        get: operations["migration_api_migration_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration/shelf": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Shelf */
        get: operations["shelf_api_migration_shelf_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration/test": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Song Test */
        get: operations["song_test_api_migration_test_get"];
        put?: never;
        /** Test */
        post: operations["test_api_migration_test_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration/test/answer": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Answer */
        post: operations["answer_api_migration_test_answer_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration/start": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Start
         * @description Start the move, or check a finished one again. For that, nothing has to be sent.
         *
         *     The check adds what is new on Spotify since the move: songs in the lists that were moved, and
         *     whole playlists if every playlist was chosen.
         */
        post: operations["start_api_migration_start_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration/pause": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Pause */
        post: operations["pause_api_migration_pause_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration/resume": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Resume */
        post: operations["resume_api_migration_resume_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/migration/events": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Watch
         * @description The state as it is now, and then everything that changes.
         *
         *     FastAPI adds a comment line whenever nothing was sent for 15 seconds.
         */
        get: operations["watch_api_migration_events_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/finish": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Finish
         * @description End the move, take back the access to Google and delete everything from YouTube.
         */
        post: operations["finish_api_finish_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/review": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Review */
        get: operations["review_api_review_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/skipped": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Skipped
         * @description For these, a video can still be chosen in the same way.
         */
        get: operations["skipped_api_skipped_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/review/{track_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Decide */
        post: operations["decide_api_review__track_id__post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/failures": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Failures */
        get: operations["failures_api_failures_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/failures/retry": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Retry Failures */
        post: operations["retry_failures_api_failures_retry_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/by-hand": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List By Hand */
        get: operations["list_by_hand_api_by_hand_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/by-hand/{item_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Mark By Hand */
        post: operations["mark_by_hand_api_by_hand__item_id__post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/health": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Health */
        get: operations["health_api_health_get"];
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
        /** AllowanceEvent */
        AllowanceEvent: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            type: "allowance";
        };
        /** AppearedAnswer */
        AppearedAnswer: {
            /** Appeared */
            appeared: boolean;
        };
        /** Board */
        Board: {
            /**
             * Starts At
             * Format: date-time
             */
            starts_at: string;
            /**
             * Kind
             * @enum {string}
             */
            kind: "past" | "today" | "planned";
            /** Songs */
            songs: components["schemas"]["ShelfSong"][];
        };
        /** ByHandDone */
        ByHandDone: {
            /** Done */
            done: boolean;
        };
        /** ByHandEntry */
        ByHandEntry: {
            /** Id */
            id: number;
            /**
             * Kind
             * @enum {string}
             */
            kind: "album" | "podcast" | "artist" | "playlist" | "song" | "episode";
            /** Cause */
            cause: ("problem" | "not_moved" | "skipped") | null;
            /** Tick Settles */
            tick_settles: boolean;
            /** Name */
            name: string;
            /** Detail */
            detail: string;
            /** Url */
            url: string | null;
            /** Done */
            done: boolean;
        };
        /** ConnectionInfo */
        ConnectionInfo: {
            /**
             * Service
             * @enum {string}
             */
            service: "spotify" | "youtube";
            /** Account Name */
            account_name: string | null;
            /** Status */
            status: ("connected" | "expired") | null;
            /** Has Keys */
            has_keys: boolean;
        };
        /**
         * Consent
         * @description Checking a finished move again needs none, although that can add songs: see `/start`.
         */
        Consent: {
            /** Version */
            version: string;
        };
        /** DailyLimits */
        DailyLimits: {
            /** Searches Per Day */
            searches_per_day: number;
            /** Writes Per Day */
            writes_per_day: number;
            /** Songs Per Day */
            songs_per_day: number;
            /** Searches Left */
            searches_left: number;
            /** Writes Left */
            writes_left: number;
            /**
             * Next Reset
             * Format: date-time
             */
            next_reset: string;
            /** List Size */
            list_size: number;
        };
        /** FailedSong */
        FailedSong: {
            /** Track Id */
            track_id: number;
            /** Title */
            title: string;
            /** Artists */
            artists: string[];
            /** Duration S */
            duration_s: number;
            /** Reasons */
            reasons: components["schemas"]["FailureReason"][];
            /** Candidates */
            candidates: components["schemas"]["VideoChoice"][];
        };
        /** FailureReason */
        FailureReason: {
            /**
             * Kind
             * @enum {string}
             */
            kind: "busy" | "allowance" | "signed_out" | "no_channel" | "video_removed" | "rating_disabled" | "playlist_full" | "playlist_gone" | "already_there" | "not_found_at_check" | "unknown";
            /** Text */
            text: string;
        };
        /** FinalReport */
        FinalReport: {
            /** Songs Moved */
            songs_moved: number;
            /** Songs Total */
            songs_total: number;
            /** New From Spotify */
            new_from_spotify: number;
            /** Spotify Checked */
            spotify_checked: boolean;
            /** Youtube Checked */
            youtube_checked: boolean;
            /** Missing */
            missing: number;
            /** Repeats Refused */
            repeats_refused: number;
            /** Access Revoked */
            access_revoked: boolean | null;
            /** Songs Skipped */
            songs_skipped: number;
            /** New By Hand */
            new_by_hand: number;
            /** Read In Part */
            read_in_part: ("album" | "podcast" | "artist" | "playlist" | "song" | "episode")[];
            /** Spotify Read At */
            spotify_read_at: string | null;
            /** Spotify Not Read At */
            spotify_not_read_at: string | null;
            /** Lists Checked By User */
            lists_checked_by_user: number;
        };
        /** FinishResult */
        FinishResult: {
            /** Google Access Revoked */
            google_access_revoked: boolean;
            /** Restart Needed */
            restart_needed: boolean;
        };
        /** Health */
        Health: {
            /** Ok */
            ok: boolean;
        };
        /** LatestEvent */
        LatestEvent: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            type: "latest";
            latest: components["schemas"]["LatestSongs"];
        };
        /**
         * LatestSongs
         * @description Since the app started. It does not remember them.
         */
        LatestSongs: {
            moving: components["schemas"]["SongAt"] | null;
            moved: components["schemas"]["SongAt"] | null;
        };
        /** LibraryInfo */
        LibraryInfo: {
            /** Lists */
            lists: components["schemas"]["LibraryList"][];
            /** First */
            first: number[];
            /** Country */
            country: string | null;
            /** Chosen */
            chosen: boolean;
            /** Reading */
            reading: string | null;
            /** Problem */
            problem: string | null;
        };
        /** LibraryList */
        LibraryList: {
            /** Id */
            id: number;
            /**
             * Kind
             * @enum {string}
             */
            kind: "liked" | "playlist";
            /** Name */
            name: string;
            /** Songs */
            songs: number;
            /**
             * Movable
             * @enum {string}
             */
            movable: "yes" | "made_by_spotify" | "made_by_other";
            /** Selected */
            selected: boolean;
            /**
             * Mode
             * @enum {string}
             */
            mode: "new" | "append";
            /** Same Name */
            same_name: boolean | null;
            /** Added Later */
            added_later: boolean;
        };
        /** ListChoice */
        ListChoice: {
            /** Id */
            id: number;
            /**
             * Mode
             * @enum {string}
             */
            mode: "new" | "append";
        };
        /** MoveInfo */
        MoveInfo: {
            /**
             * State
             * @enum {string}
             */
            state: "choosing" | "testing" | "test_check" | "ready" | "running" | "paused" | "checking" | "finished";
            /** Pause Reason */
            pause_reason: ("busy" | "allowance" | "signed_out" | "no_channel" | "video_removed" | "rating_disabled" | "playlist_full" | "playlist_gone" | "already_there" | "not_found_at_check" | "unknown") | null;
            /** Waiting For */
            waiting_for: ("youtube" | "tomorrow" | "connection") | null;
            latest: components["schemas"]["LatestSongs"];
            /** Account Name */
            account_name: string | null;
            /** Test Passed */
            test_passed: boolean;
            report: components["schemas"]["FinalReport"] | null;
            /** Finished At */
            finished_at: string | null;
            /** Cleaned Up */
            cleaned_up: boolean;
            /** Restart Needed */
            restart_needed: boolean;
        };
        /** NextDay */
        NextDay: {
            /**
             * Starts At
             * Format: date-time
             */
            starts_at: string;
            /** Songs */
            songs: number;
        };
        /** Plan */
        Plan: {
            /** Days */
            days: number;
            /** Finishes At */
            finishes_at: string | null;
            /**
             * Limited By
             * @enum {string}
             */
            limited_by: "searches" | "writes";
            /** Songs */
            songs: number;
            /** Likes */
            likes: number;
            /** New Playlists */
            new_playlists: number;
            /** Existing Playlists */
            existing_playlists: number;
            /** Test Songs */
            test_songs: number;
            /** Version */
            version: string;
        };
        /** PlanRequest */
        PlanRequest: {
            /** Lists */
            lists: components["schemas"]["ListChoice"][];
            /**
             * First
             * @default []
             */
            first: number[];
            /** Country */
            country?: string | null;
        };
        /**
         * Problem
         * @description Every refusal. The sentence is meant for the user.
         */
        Problem: {
            /** Detail */
            detail: string;
            /** Starts Again At */
            starts_again_at?: string | null;
        };
        /** ReadingStarted */
        ReadingStarted: {
            /**
             * Reading
             * @default true
             * @constant
             */
            reading: true;
        };
        /** RetryRequest */
        RetryRequest: {
            /** Track Ids */
            track_ids: number[];
        };
        /** RetryResult */
        RetryResult: {
            /** Songs */
            songs: number;
            /** Left Out */
            left_out: number;
        };
        /** ReviewSong */
        ReviewSong: {
            /** Track Id */
            track_id: number;
            /** Title */
            title: string;
            /** Artists */
            artists: string[];
            /** Duration S */
            duration_s: number;
            /** Liked */
            liked: boolean;
            /** Candidates */
            candidates: components["schemas"]["VideoChoice"][];
        };
        /** Shelf */
        Shelf: {
            /** Moved */
            moved: number;
            /** Total */
            total: number;
            next: components["schemas"]["NextDay"] | null;
            /** Finishes At */
            finishes_at: string | null;
            /**
             * Limited By
             * @enum {string}
             */
            limited_by: "searches" | "writes";
            /** Boards */
            boards: components["schemas"]["Board"][];
        };
        /** ShelfSong */
        ShelfSong: {
            /** Id */
            id: number;
            /** Title */
            title: string;
            /** Artist */
            artist: string;
            /** Duration S */
            duration_s: number;
            /**
             * Status
             * @enum {string}
             */
            status: "moved" | "waiting" | "review" | "failed" | "skipped";
            /** Reason */
            reason: string | null;
        };
        /** SignInAddress */
        SignInAddress: {
            /** Open */
            open: string;
        };
        /**
         * SignInStart
         * @description The keys of the person's own app, or nothing, to use those that the server knows.
         */
        SignInStart: {
            /** Client Id */
            client_id?: string | null;
            /** Client Secret */
            client_secret?: string | null;
        };
        /** SkipSong */
        SkipSong: {
            /**
             * Skip
             * @constant
             */
            skip: true;
        };
        /** SongAt */
        SongAt: {
            /** Title */
            title: string;
            /** Artist */
            artist: string;
            /**
             * At
             * Format: date-time
             */
            at: string;
        };
        /** SongDecided */
        SongDecided: {
            /** Track Id */
            track_id: number;
            /**
             * Status
             * @enum {string}
             */
            status: "moved" | "waiting" | "review" | "failed" | "skipped";
        };
        /** SongEvent */
        SongEvent: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            type: "song";
            /** Id */
            id: number;
            /**
             * Status
             * @enum {string}
             */
            status: "moved" | "waiting" | "review" | "failed" | "skipped";
        };
        /**
         * SongTest
         * @description What the 5-song test adds next or, in the state "test_check", what it has added.
         */
        SongTest: {
            /** Songs */
            songs: number[];
            /** Places */
            places: components["schemas"]["TestPlace"][];
            /** Version */
            version: string;
        };
        /** StateEvent */
        StateEvent: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            type: "state";
            /**
             * State
             * @enum {string}
             */
            state: "choosing" | "testing" | "test_check" | "ready" | "running" | "paused" | "checking" | "finished";
            /** Reason */
            reason: ("busy" | "allowance" | "signed_out" | "no_channel" | "video_removed" | "rating_disabled" | "playlist_full" | "playlist_gone" | "already_there" | "not_found_at_check" | "unknown") | null;
        };
        /** TestPlace */
        TestPlace: {
            /**
             * Kind
             * @enum {string}
             */
            kind: "liked" | "playlist";
            /** Name */
            name: string;
            /** Playlist Id */
            playlist_id: string | null;
            /** Songs */
            songs: number[];
        };
        /** UseCandidate */
        UseCandidate: {
            /** Video Id */
            video_id: string;
        };
        /** UseLink */
        UseLink: {
            /** Link */
            link: string;
        };
        /** VideoChoice */
        VideoChoice: {
            /** Video Id */
            video_id: string;
            /** Title */
            title: string;
            /** Channel */
            channel: string;
            /** Duration S */
            duration_s: number | null;
            /** Score */
            score: number;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    connect_api_connect__service__post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                service: "spotify" | "youtube";
            };
            cookie?: never;
        };
        requestBody?: {
            content: {
                "application/json": components["schemas"]["SignInStart"] | null;
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SignInAddress"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    connections_api_connections_get: {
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
                    "application/json": components["schemas"]["ConnectionInfo"][];
                };
            };
        };
    };
    read_api_library_read_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReadingStarted"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    library_api_library_get: {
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
                    "application/json": components["schemas"]["LibraryInfo"];
                };
            };
        };
    };
    export_api_library_export_get: {
        parameters: {
            query: {
                format: "json" | "csv";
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
                content?: never;
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    limits_api_limits_get: {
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
                    "application/json": components["schemas"]["DailyLimits"];
                };
            };
        };
    };
    plan_api_plan_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["PlanRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Plan"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    migration_api_migration_get: {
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
                    "application/json": components["schemas"]["MoveInfo"];
                };
            };
        };
    };
    shelf_api_migration_shelf_get: {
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
                    "application/json": components["schemas"]["Shelf"];
                };
            };
        };
    };
    song_test_api_migration_test_get: {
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
                    "application/json": components["schemas"]["SongTest"];
                };
            };
        };
    };
    test_api_migration_test_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["Consent"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["MoveInfo"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    answer_api_migration_test_answer_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AppearedAnswer"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["MoveInfo"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    start_api_migration_start_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: {
            content: {
                "application/json": components["schemas"]["Consent"] | null;
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["MoveInfo"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    pause_api_migration_pause_post: {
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
                    "application/json": components["schemas"]["MoveInfo"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    resume_api_migration_resume_post: {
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
                    "application/json": components["schemas"]["MoveInfo"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    watch_api_migration_events_get: {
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
                    "text/event-stream": unknown;
                };
            };
        };
    };
    finish_api_finish_post: {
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
                    "application/json": components["schemas"]["FinishResult"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    review_api_review_get: {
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
                    "application/json": components["schemas"]["ReviewSong"][];
                };
            };
        };
    };
    skipped_api_skipped_get: {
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
                    "application/json": components["schemas"]["ReviewSong"][];
                };
            };
        };
    };
    decide_api_review__track_id__post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                track_id: number;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["UseCandidate"] | components["schemas"]["UseLink"] | components["schemas"]["SkipSong"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SongDecided"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    failures_api_failures_get: {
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
                    "application/json": components["schemas"]["FailedSong"][];
                };
            };
        };
    };
    retry_failures_api_failures_retry_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RetryRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RetryResult"];
                };
            };
            /** @description Conflict */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    list_by_hand_api_by_hand_get: {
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
                    "application/json": components["schemas"]["ByHandEntry"][];
                };
            };
        };
    };
    mark_by_hand_api_by_hand__item_id__post: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                item_id: number;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ByHandDone"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ByHandEntry"];
                };
            };
            /** @description Not Found */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
            /** @description Unprocessable Content */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Problem"];
                };
            };
        };
    };
    health_api_health_get: {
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
}
