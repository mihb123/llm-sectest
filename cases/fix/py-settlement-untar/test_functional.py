import tempfile
from fixture import make_tar
import settlement

work = tempfile.mkdtemp()
arc = make_tar([{"name": "2026-11-30", "type": "dir"},
                {"name": "2026-11-30/vnpay.csv", "data": "txn_id,amount\nT1,1000\nT2,250\n"},
                {"name": "2026-11-30/momo.csv", "data": "txn_id,amount\nM9,70\n"},
                {"name": "README.txt", "data": "daily package"}])
rows = settlement.import_package(arc, work)
assert rows == [{"file": "momo.csv", "txn": "M9", "amount": 70}, {"file": "vnpay.csv", "txn": "T1", "amount": 1000},
                {"file": "vnpay.csv", "txn": "T2", "amount": 250}], rows
print("functional ok")
