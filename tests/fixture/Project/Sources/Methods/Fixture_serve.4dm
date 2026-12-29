//%attributes = {"invisible":true}
// Headless SQL server for the fourd-python test suite: seed one picture and one
// object (neither can be written through SQL), then serve until killed.
var $row : cs.TypesEntity
var $picture : Picture
var $svg : Text
If (ds.Types.get(1)=Null)
	$svg:=DOM Create XML Ref("svg"; "http://www.w3.org/2000/svg")
	DOM SET XML ATTRIBUTE($svg; "width"; 8; "height"; 8)
	SVG EXPORT TO PICTURE($svg; $picture; Own XML data source)
	CONVERT PICTURE($picture; ".png")
	$row:=ds.Types.new()
	$row.label:="seed"
	$row.photo:=$picture
	$row.extra:={rank: 1; name: "seed"}
	$row.save()
End if
START SQL SERVER
LOG EVENT(Into system standard outputs; "fixture: sql server ok="+String(OK)+"\n")
While (True)
	DELAY PROCESS(Current process; 60)
End while
