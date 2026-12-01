<?xml version="1.0"?>
<xsl:stylesheet version="2.0"
                xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
                xmlns:xs="http://www.w3.org/2001/XMLSchema"
                exclude-result-prefixes="xs">

  <!-- Called by make-defdict; inDir is the URI of the dictionary's src directory. -->
  <xsl:param name="inDir" as="xs:string" required="yes"/>
  <xsl:param name="inFile" as="xs:string" select="'*.xml'"/>
  <xsl:param name="TNUM" as="xs:string" select="'all'"/>

  <xsl:output method="text" encoding="UTF-8"/>

  <xsl:template name="main">
    <xsl:if test="not($TNUM = ('first', 'all'))">
      <xsl:message terminate="yes">TNUM must be 'first' or 'all'.</xsl:message>
    </xsl:if>

    <xsl:variable name="files" select="collection(concat(iri-to-uri($inDir), '?select=', $inFile, ';on-error=fail'))"/>
    <xsl:if test="empty($files)">
      <xsl:message terminate="yes">No dictionary XML files found in <xsl:value-of select="$inDir"/>.</xsl:message>
    </xsl:if>

    <xsl:text>LEXICON Root&#10;</xsl:text>
    <xsl:variable name="def-space" select="if ($TNUM = 'first') then '_' else '&#160;'"/>
    <xsl:for-each select="$files/r/e">
      <!-- The string value of d includes the displayed text of inline d_ref links. -->
      <xsl:variable name="definitions" select="dg/d[normalize-space(.)]"/>
      <xsl:for-each select="lg/l[normalize-space(.)]">
        <xsl:variable name="lemma" select="replace(translate(normalize-space(.), ' ', '_'), '([%!:;#0])', '%$1')"/>
        <xsl:for-each select="if ($TNUM = 'first') then $definitions[1] else $definitions">
          <xsl:variable name="definition" select="replace(translate(normalize-space(.), ' ', $def-space), '([%!:;#0])', '%$1')"/>
          <xsl:value-of select="concat($lemma, ':', $definition, ' # ;&#10;')"/>
        </xsl:for-each>
      </xsl:for-each>
    </xsl:for-each>
  </xsl:template>
</xsl:stylesheet>
