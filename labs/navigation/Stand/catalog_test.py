"""Regression probes for local headings, filters and exact record IDs on the H: catalog."""
from catalog import query
from pathlib import Path


def check():
    for phrase, target in [
        ('погода в игре','008-weather'),
        ('завалилась камера','038-android-tracking'),
        ('почему всё черное','037-range'),
        ('возврат по той же улице','039-ascent'),
        ('повторный проезд','036-returns'),
        ('где дёргался скутер','024-steering'),
        ('распознавание андроид','022-openings'),
        ('как ехал на подъёме','030-grades'),
        ('контуры горизонта','031-camera'),
        ('почему не строится маршрут на мосту','023-bridges'),
        ('NAV-20261220-022','022-openings')
    ]:
        results=query(phrase,phase='decision',priority='P1',limit=5)
        assert any(target in Path(row[1]).stem for row in results), (phrase,target)
        for key,path,date,priority,phase,size in results:
            assert priority=='P1'and phase=='decision'and size>0
            assert Path(path).is_file()
        print(phrase,'→',Path(results[0][1]).stem)
    assert not query('NAV-11111111-444')
    assert not query('NAV-20261220-022',phase='decision',since='2100-01-01')
    row=query('NAV-20261220-022',phase='decision',limit=1)[0]
    assert query(row[0])==[row]
    assert query(row[0],phase='temporary')==[]
    notes=[]
    assert query('повороты на скутере фываопконтроль',phase='decision',notes=notes)
    assert notes


if __name__=='__main__':check()
