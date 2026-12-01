package com.greensense.disclosure_ingestor.repository;

import com.greensense.disclosure_ingestor.model.Report;
import com.greensense.disclosure_ingestor.model.ReportStatus;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.transaction.annotation.Transactional;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface ReportRepository extends JpaRepository<Report, Long> {

    Optional<Report> findBySha256(String sha256);

    List<Report> findByCompanyContainingIgnoreCaseOrderByFiscalYearDesc(String company);

    List<Report> findAllByOrderByCreatedAtDesc();

    /**
     * Deletes the report unless it has one of the given statuses, in one statement, so a worker
     * cannot pick the report up between the check and the delete. Returns the rows deleted (0 or 1).
     * Chunks, claims, evidence and verdicts go with it through ON DELETE CASCADE in the schema.
     */
    @Modifying
    @Transactional
    @Query("DELETE FROM Report r WHERE r.id = :id AND r.status NOT IN :busy")
    int deleteUnlessIn(@Param("id") long id, @Param("busy") Collection<ReportStatus> busy);
}
