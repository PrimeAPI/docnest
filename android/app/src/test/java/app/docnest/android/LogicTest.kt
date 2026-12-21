package app.docnest.android

import app.docnest.android.api.FilingSuggestion
import app.docnest.android.api.parseServer
import app.docnest.android.share.pdfName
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
}
