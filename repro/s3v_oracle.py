"""S3 versioning as the AWS documentation describes it, for one bucket.

Used by s3v_replay.py as the oracle. Version ids are symbolic: "null" or
"v1", "v2", ... in the order the oracle hands them out.

Sources (User Guide and API Reference):
- PutBucketVersioning: Enabled, "All objects added to the bucket receive a
  unique version ID"; Suspended, "All objects added to the bucket receive
  the version ID null".
- Adding objects to versioning-suspended buckets: "If a null version is
  already in the bucket and you add another object with the same key, the
  added object overwrites the original null version. If there are versioned
  objects in the bucket, the version you PUT becomes the current version of
  the object ... Version 111111 is not overwritten."
- DeleteObject: unversioned, "permanently deletes the object"; enabled,
  "inserts a delete marker, which becomes the current version"; suspended,
  "removes the object that has a null versionId, if there is one, and
  inserts a delete marker that becomes the current version of the object".
  With versionId: "Using this query parameter permanently deletes the
  version. If the object deleted is a delete marker, Amazon S3 sets the
  response header x-amz-delete-marker to true."
- Deleting objects from versioning-suspended buckets: "Even in a
  versioning-suspended bucket, the bucket owner can permanently delete a
  specified version by including the version ID in the DELETE request".
- Working with delete markers: GET without versionId on a marker, 404 and
  x-amz-delete-marker: true; GET with the marker's versionId, 405 and
  x-amz-delete-marker: true.
- Listing objects from a versioning-enabled bucket: "Amazon S3 returns
  object versions in the order in which they were stored, with the most
  recently stored returned first."
"""


class Oracle:
    def __init__(self):
        self.state = "Unversioned"
        self.versions = {}  # key -> list of dicts, oldest first: {id, marker, body}
        self.n = 0

    def _new_id(self):
        self.n += 1
        return f"v{self.n}"

    # --- operations; each returns the response fields the replayer compares

    def set_versioning(self, status):
        self.state = status
        return {}

    def put(self, key, body):
        vs = self.versions.setdefault(key, [])
        if self.state == "Enabled":
            vid = self._new_id()
        else:
            vid = "null"
            # the null version (object or marker) is overwritten
            vs[:] = [v for v in vs if v["id"] != "null"]
        vs.append({"id": vid, "marker": False, "body": body})
        return {"VersionId": vid if self.state != "Unversioned" else None}

    def delete(self, key):
        vs = self.versions.setdefault(key, [])
        if self.state == "Unversioned":
            vs.clear()
            return {"DeleteMarker": None, "VersionId": None}
        if self.state == "Enabled":
            vid = self._new_id()
        else:
            vid = "null"
            vs[:] = [v for v in vs if v["id"] != "null"]
        vs.append({"id": vid, "marker": True, "body": None})
        return {"DeleteMarker": True, "VersionId": vid}

    def delete_version(self, key, vid):
        vs = self.versions.setdefault(key, [])
        hit = [v for v in vs if v["id"] == vid]
        vs[:] = [v for v in vs if v["id"] != vid]
        was_marker = bool(hit) and hit[0]["marker"]
        return {"DeleteMarker": True if was_marker else None, "VersionId": vid}

    # --- observations

    def get(self, key):
        vs = self.versions.get(key) or []
        if not vs:
            return {"status": 404, "delete_marker": None}
        cur = vs[-1]
        if cur["marker"]:
            return {"status": 404, "delete_marker": True}
        return {"status": 200, "body": cur["body"]}

    def get_version(self, key, vid):
        for v in self.versions.get(key) or []:
            if v["id"] == vid:
                if v["marker"]:
                    return {"status": 405, "delete_marker": True}
                return {"status": 200, "body": v["body"]}
        return {"status": 404}

    def list_versions(self, key):
        """Newest first: (id, is_marker, is_latest)."""
        vs = list(reversed(self.versions.get(key) or []))
        return [(v["id"], v["marker"], i == 0) for i, v in enumerate(vs)]

    def known_ids(self, key):
        return [v["id"] for v in self.versions.get(key) or []]
