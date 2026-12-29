// snapshot with the KERNAL banked out ($01 = $35). `sub` calls the RAM routine at $E000; the
// program maps the KERNAL in again only after (`LDA #$37 / STA $01`), so the port can be $37
// somewhere, but every call into $E000 is made with it out: A after `jsr sub` is $05
* = $8000
start:  jsr sub
show:   sta $0400
        lda #$37
        sta $01
done:   jmp done
sub:    jsr under
        rts
* = $e000
under:  lda #$05
        rts
