package app.docnest.android

import app.docnest.android.api.FilingSuggestion
import app.docnest.android.api.parseServer
import app.docnest.android.share.pdfName
import app.docnest.android.api.Ref
import app.docnest.android.ui.Facts
import app.docnest.android.ui.changes
import app.docnest.android.api.PendingPaper
import app.docnest.android.ui.piles
import app.docnest.android.ui.thickness
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LogicTest {
    @Test
    fun `server must be https except a local dev server in debug builds`() {
        assertEquals("https://docs.example.com/", parseServer("docs.example.com", false).toString())
        assertEquals("https://docs.example.com/", parseServer(" https://docs.example.com/ ", false).toString())
        assertNull(parseServer("http://docs.example.com", false))
        assertNull(parseServer("http://docs.example.com", true))
        assertNull(parseServer("http://localhost:8099", false))
        assertEquals("http://localhost:8099/", parseServer("http://localhost:8099", true).toString())
        assertNull(parseServer("", false))
    }

    @Test
    fun `suggested target joins the existing path and the new folders`() {
        assertEquals("Versicherungen / Kfz", FilingSuggestion(1, "Versicherungen", listOf("Kfz")).target)
        assertEquals("Neu", FilingSuggestion(null, "", listOf("Neu")).target)
        assertEquals("A / B", FilingSuggestion(2, "A / B").target)
    }

    @Test
    fun `pdf names are safe file names`() {
        assertEquals("Rechnung 03_2026.pdf", pdfName("Rechnung 03/2026"))
        assertEquals("document.pdf", pdfName("///"))
        assertEquals(84, pdfName("x".repeat(200)).length)
    }

    @Test
    fun `an edit sends only what changed`() {
        val before = Facts("Rechnung", "2026-12-12", Ref(1, "Dr. Beispiel"), Ref(2, "Invoice"))
        assertEquals("{}", changes(before, "Rechnung ", "2026-12-12", "Dr. Beispiel", 1, 2).toString())
        assertEquals(
            """{"title":"Zahnreinigung","clear_document_date":true,"correspondent_name":"Praxis Neu","document_type_id":3}""",
            changes(before, "Zahnreinigung", null, " Praxis Neu ", null, 3).toString(),
        )
        assertEquals("""{"correspondent_id":7}""", changes(before, "Rechnung", "2026-12-12", "Other", 7, 2).toString())
        assertEquals("""{"clear_correspondent":true}""", changes(before, "Rechnung", "2026-12-12", "", null, 2).toString())
        assertEquals("""{"document_date":"2027-01-03"}""", changes(Facts("A", null, null, null), "A", "2027-01-03", "", null, null).toString())
    }

    @Test
    fun `waiting paper is grouped into piles by folder, no folder last`() {
        fun doc(id: String, folder: Pair<Int, String>?, sheets: Int) =
            PendingPaper(id, id, "2026-12-01T10:00:00Z", sheets = sheets, folderId = folder?.first, folder = folder?.second)
        val got = piles(listOf(doc("a", null, 1), doc("b", 3 to "Wohnung", 2), doc("c", 1 to "Bank", 1), doc("d", 3 to "Wohnung", 4)))
        assertEquals(listOf("Bank", "Wohnung", "No folder"), got.map { it.label })
        assertEquals(listOf(2, 6), got.filter { it.label == "Wohnung" }.map { it.count to it.sheets }.single().toList())
    }

    @Test
    fun `paper thickness reads like a ruler`() {
        assertEquals("0.1 mm", thickness(1))
        assertEquals("9.9 mm", thickness(99))
        assertEquals("1.2 cm", thickness(120))
    }
}
