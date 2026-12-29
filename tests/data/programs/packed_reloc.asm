// packed_reloc: the same payload, but the stub first copies the decruncher to $0100 and runs it
// from there (two stages: the relocated decruncher, then the program at $2000)
#import "packed_body.inc"
BasicUpstart2(start)
start:  ldx #decrunch_end - decrunch - 1
copy:   lda decrunch,x
        sta $0100,x
        dex
        bpl copy
        jmp $0100
decrunch:
.pseudopc $0100 {
        lda #$5a
        sta $02
        lda #<payload
        sta $fb
        lda #>payload
        sta $fc
        lda #$00
        sta $fd
        lda #$20
        sta $fe
        ldx #8
        ldy #0
next:   lda $02
        asl
        bcc keep
        eor #$1d
keep:   sta $02
        eor ($fb),y
        sta ($fd),y
        iny
        bne next
        inc $fc
        inc $fe
        dex
        bne next
        jmp $2000
}
decrunch_end:
payload:
        Payload()
